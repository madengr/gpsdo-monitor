"""Predict when GPS satellites will cross a receiver's elevation mask."""

from dataclasses import dataclass
import json
import logging
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic, time
from urllib.request import Request, urlopen

from sgp4.api import Satrec


TLE_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=gps-ops&FORMAT=TLE"
_SOURCE = "CelesTrak"
_DAY = 86400
_UNIX_JD = 2440587.5
_REFRESH_SECONDS = 2 * 3600
_MAX_ELEMENT_AGE = 7 * _DAY
_MAX_RESPONSE_BYTES = 32768
_MAX_ORBITS = 64
_CACHE_SECONDS = 60
_SEARCH_MARGIN = 12 * 3600
_SCAN_STEP = 120
_TRACK_STEP = 300
_EVENT_RESOLUTION = 0.5
_GPS_PRN = re.compile(r"\(PRN\s+(\d{1,2})\)\s*$", re.IGNORECASE)
_WGS84_A = 6378.137
_WGS84_F = 1 / 298.257223563
_WGS84_B = _WGS84_A * (1 - _WGS84_F)
_ECCENTRICITY_SQ = _WGS84_F * (2 - _WGS84_F)
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Orbit:
    name: str
    prn: int
    satellite: Satrec
    epoch: float


def _checksum_ok(line):
    if len(line) != 69 or not line.isascii() or not line[-1].isdigit():
        return False
    checksum = sum(int(char) if char.isdigit() else char == "-" for char in line[:-1])
    return checksum % 10 == int(line[-1])


def _parse_tles(body):
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if not lines or len(lines) % 3 or len(lines) > 3 * _MAX_ORBITS:
        raise ValueError("The CelesTrak feed did not return named TLE records.")

    orbits = {}
    for name, line1, line2 in zip(lines[::3], lines[1::3], lines[2::3], strict=True):
        if not line1.startswith("1 ") or not line2.startswith("2 ") or line1[2:7] != line2[2:7]:
            raise ValueError("The CelesTrak feed returned an unmatched TLE pair.")
        if not _checksum_ok(line1) or not _checksum_ok(line2):
            raise ValueError("The CelesTrak feed returned a TLE with an invalid checksum.")
        name = name.removeprefix("0 ").strip()
        match = _GPS_PRN.search(name)
        if match is None or not 1 <= (prn := int(match[1])) <= 32:
            continue
        sat = Satrec.twoline2rv(line1, line2)
        epoch = (sat.jdsatepoch - _UNIX_JD + sat.jdsatepochF) * _DAY
        if not math.isfinite(epoch) or sat.error:
            raise ValueError("The CelesTrak feed returned an unusable GPS orbit.")
        previous = orbits.get(prn)
        if previous is None or epoch > previous.epoch:
            orbits[prn] = _Orbit(name, prn, sat, epoch)
    if not orbits:
        raise ValueError("The CelesTrak feed returned no TLEs with a GPS PRN.")
    return tuple(orbits.values())


def _download_tles():
    request = Request(TLE_URL, headers={"User-Agent": "GPSCON-Pi/1.0", "Accept": "text/plain"})
    with urlopen(request, timeout=8) as response:
        body = response.read(_MAX_RESPONSE_BYTES + 1)
    if len(body) > _MAX_RESPONSE_BYTES:
        raise ValueError("The CelesTrak response exceeded the expected TLE feed size.")
    return body.decode("ascii")


@dataclass(frozen=True)
class _Site:
    sin_lat: float
    cos_lat: float
    sin_lon: float
    cos_lon: float
    x: float
    y: float
    z: float

    @classmethod
    def from_geodetic(cls, latitude, longitude, altitude_m):
        lat, lon = math.radians(latitude), math.radians(longitude)
        sin_lat, cos_lat = math.sin(lat), math.cos(lat)
        sin_lon, cos_lon = math.sin(lon), math.cos(lon)
        altitude_km = altitude_m / 1000
        radius = _WGS84_A / math.sqrt(1 - _ECCENTRICITY_SQ * sin_lat * sin_lat)
        return cls(
            sin_lat, cos_lat, sin_lon, cos_lon,
            (radius + altitude_km) * cos_lat * cos_lon,
            (radius + altitude_km) * cos_lat * sin_lon,
            (radius * (1 - _ECCENTRICITY_SQ) + altitude_km) * sin_lat,
        )

    def look(self, position):
        x, y, z = position[0] - self.x, position[1] - self.y, position[2] - self.z
        meridian = self.cos_lon * x + self.sin_lon * y
        east = -self.sin_lon * x + self.cos_lon * y
        north = -self.sin_lat * meridian + self.cos_lat * z
        up = self.cos_lat * meridian + self.sin_lat * z
        azimuth = math.degrees(math.atan2(east, north)) % 360
        elevation = math.degrees(math.atan2(up, math.hypot(east, north)))
        return azimuth, elevation


def _position(satellite, at):
    days, seconds = divmod(at, _DAY)
    jd, fraction = _UNIX_JD + days, seconds / _DAY
    error, (x, y, z), _ = satellite.sgp4(jd, fraction)
    if error or not all(math.isfinite(value) for value in (x, y, z)):
        raise ArithmeticError(f"SGP4 could not propagate satellite {satellite.satnum}.")

    # Vallado's GMST rotation from TEME to pseudo-Earth-fixed coordinates.
    # UTC approximates UT1 and polar motion is negligible for pass planning.
    centuries = (jd - 2451545.0 + fraction) / 36525
    gmst = 67310.54841 + centuries * (
        876600 * 3600 + 8640184.812866 + centuries * (0.093104 - centuries * 0.0000062)
    )
    angle = (gmst % _DAY) * math.tau / _DAY
    cos_angle, sin_angle = math.cos(angle), math.sin(angle)
    return x * cos_angle + y * sin_angle, -x * sin_angle + y * cos_angle, z


def _subpoint(position):
    x, y, z = position
    horizontal = math.hypot(x, y)
    reduced = math.atan2(z * _WGS84_A, horizontal * _WGS84_B)
    latitude = math.atan2(
        z + _WGS84_B * _ECCENTRICITY_SQ / (1 - _ECCENTRICITY_SQ) * math.sin(reduced) ** 3,
        horizontal - _WGS84_A * _ECCENTRICITY_SQ * math.cos(reduced) ** 3,
    )
    return math.degrees(latitude), math.degrees(math.atan2(y, x))


def _extremum(elevation, left, right, direction):
    while right - left > _EVENT_RESOLUTION:
        third = (right - left) / 3
        low, high = left + third, right - third
        if direction * elevation(low) < direction * elevation(high):
            left = low
        else:
            right = high
    at = (left + right) / 2
    return at, elevation(at)


def _crossing(elevation, left, right, mask, rising):
    while right - left > _EVENT_RESOLUTION:
        mid = (left + right) / 2
        if (elevation(mid) >= mask) == rising:
            right = mid
        else:
            left = mid
    return right if rising else left


def _pass_samples(elevation, start, end):
    count = math.ceil((end - start) / _SCAN_STEP)
    times = [start + index * (end - start) / count for index in range(count + 1)]
    coarse = [(at, elevation(at)) for at in times]
    extrema = []
    for (left, low), (_, middle), (right, high) in zip(coarse, coarse[1:], coarse[2:]):
        if middle >= low and middle >= high and middle > min(low, high):
            extrema.append(_extremum(elevation, left, right, 1))
        elif middle <= low and middle <= high and middle < max(low, high):
            extrema.append(_extremum(elevation, left, right, -1))
    return sorted(coarse + extrema)


def _visible_intervals(elevation, samples, mask):
    aos = None
    visible = samples[0][1] >= mask
    for (left, _), (right, upper) in zip(samples, samples[1:]):
        next_visible = upper >= mask
        if next_visible == visible:
            continue
        boundary = _crossing(elevation, left, right, mask, next_visible)
        if next_visible:
            aos = boundary
        else:
            yield aos, boundary
        visible = next_visible
    if visible:
        yield aos, None


def _orbital_passes(orbit, site, start, end, mask):
    satellite = orbit.satellite

    def elevation(at):
        return site.look(_position(satellite, at))[1]

    samples = _pass_samples(elevation, start - _SEARCH_MARGIN, end + _SEARCH_MARGIN)
    for aos, los in _visible_intervals(elevation, samples, mask):
        if (aos is not None and aos > end) or (los is not None and los < start):
            continue
        first = samples[0][0] if aos is None else aos
        last = samples[-1][0] if los is None else los
        peak_at, peak_elevation = max(
            ((at, angle) for at, angle in samples if first <= at <= last),
            key=lambda sample: sample[1],
            default=(first, elevation(first)),
        )
        count = max(1, math.ceil((last - first) / _TRACK_STEP))
        points = sorted({peak_at, *(first + index * (last - first) / count for index in range(count)), last})
        track = []
        for at in points:
            position = _position(satellite, at)
            azimuth, altitude = site.look(position)
            latitude, longitude = _subpoint(position)
            track.append({
                "at": at, "azimuth": azimuth, "elevation": altitude,
                "latitude": latitude, "longitude": longitude,
            })
        yield {
            "id": f"{satellite.satnum}-{round(first)}",
            "prn": orbit.prn, "name": orbit.name, "norad_id": satellite.satnum,
            "aos_at": aos, "peak_at": peak_at, "los_at": los,
            "aos_azimuth_deg": track[0]["azimuth"] if aos is not None else None,
            "peak_elevation_deg": peak_elevation,
            "los_azimuth_deg": track[-1]["azimuth"] if los is not None else None,
            "ongoing": aos is None or aos <= start,
            "track": track,
        }


class GPSPassPredictor:
    """Share one directory-backed TLE cache across dashboard requests."""

    def __init__(self, cache_path: Path | None = None):
        self._cache_path = Path(cache_path) if cache_path is not None else None
        self._lock = Lock()
        self._attempted_at = None
        self._attempt_tick = None
        self._fetched_at = None
        self._error = None
        self._body = None
        self._orbits = ()
        self._recent = None
        self._load_cache()

    def _load_cache(self):
        if self._cache_path is None:
            return
        try:
            with self._cache_path.open(encoding="utf-8") as handle:
                data = json.loads(handle.read(2 * _MAX_RESPONSE_BYTES))
            attempted = data.get("attempted_at")
            fetched = data.get("fetched_at")
            body = data.get("tle")
            error = data.get("error")
            if isinstance(attempted, (int, float)) and math.isfinite(attempted):
                self._attempted_at = attempted
            self._error = error if isinstance(error, str) else None
            if isinstance(body, str) and isinstance(fetched, (int, float)) and math.isfinite(fetched):
                self._orbits = _parse_tles(body)
                self._body = body
                self._fetched_at = fetched
        except FileNotFoundError:
            return
        except (AttributeError, OSError, TypeError, ValueError) as exc:
            _LOG.warning("Could not load GPS TLE cache. %s", exc)

    def _save_cache(self):
        if self._cache_path is None:
            return
        temporary = None
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._cache_path.parent, delete=False) as handle:
                temporary = Path(handle.name)
                json.dump({
                    "attempted_at": self._attempted_at, "fetched_at": self._fetched_at,
                    "error": self._error, "tle": self._body,
                }, handle)
            temporary.replace(self._cache_path)
            temporary = None
        except OSError as exc:
            _LOG.warning("Could not save GPS TLE cache. %s", exc)
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    _LOG.debug("Could not remove the temporary GPS TLE cache.", exc_info=True)

    def _refresh(self, now):
        tick = monotonic()
        if self._attempt_tick is not None and tick - self._attempt_tick < _REFRESH_SECONDS:
            return
        if self._attempted_at is not None and 0 <= now - self._attempted_at < _REFRESH_SECONDS:
            return
        self._attempt_tick = tick
        self._attempted_at = now
        self._recent = None
        try:
            body = _download_tles()
            orbits = _parse_tles(body)
            if not any(abs(now - orbit.epoch) <= _MAX_ELEMENT_AGE for orbit in orbits):
                raise ValueError("The downloaded GPS elements are outside the seven-day age limit.")
            self._orbits = orbits
            self._fetched_at = now
            self._body = body
            self._error = None
        except (OSError, ValueError) as exc:
            self._error = f"Could not refresh the CelesTrak TLE feed. {exc}"
        self._save_cache()

    def predict(self, latitude, longitude, altitude_m=0.0, elevation_mask=0.0, now=None, hours=24):
        """Return geometric visibility intervals and sky/ground tracks for one site."""
        if not all(math.isfinite(value) for value in (latitude, longitude, altitude_m, elevation_mask, hours)):
            raise ValueError("Pass predictions need a finite site, elevation mask, and forecast range.")
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError("Pass predictions need latitude and longitude in degrees.")
        if not 0 <= elevation_mask <= 90 or not 0 < hours <= 24:
            raise ValueError("Choose a 0–90° elevation mask and a forecast up to 24 hours.")

        now = time() if now is None else now
        if not math.isfinite(now):
            raise ValueError("Pass predictions need a finite UTC timestamp.")
        key = (latitude, longitude, altitude_m, elevation_mask, hours)
        with self._lock:
            self._refresh(now)
            if self._recent is not None:
                previous_key, computed_at, result = self._recent
                if previous_key == key and 0 <= now - computed_at < _CACHE_SECONDS:
                    return result
            result = self._calculate(key, now)
            self._recent = key, now, result
            return result

    def _calculate(self, key, now):
        latitude, longitude, altitude_m, elevation_mask, hours = key
        valid = [orbit for orbit in self._orbits if abs(now - orbit.epoch) <= _MAX_ELEMENT_AGE]
        result = {
            "status": "unavailable", "reason": None, "source": _SOURCE,
            "tle_at": min((orbit.epoch for orbit in valid), default=None), "fetched_at": self._fetched_at,
            "generated_at": now, "elevation_mask": elevation_mask, "hours": hours, "passes": [],
        }
        if not valid:
            result["reason"] = (
                "The CelesTrak feed has no GPS elements within seven days of the prediction time."
                if self._orbits else self._error or "Waiting for CelesTrak TLEs."
            )
            return result

        site = _Site.from_geodetic(latitude, longitude, altitude_m)
        end = now + hours * 3600
        skipped = len(self._orbits) - len(valid)
        failed = 0
        reasons = [self._error] if self._error else []
        for orbit in valid:
            try:
                result["passes"].extend(list(_orbital_passes(orbit, site, now, end, elevation_mask)))
            except ArithmeticError:
                failed += 1
        if skipped:
            reasons.append(f"Excluded {skipped} GPS element sets outside the seven-day age limit.")
        if failed:
            reasons.append(f"SGP4 could not propagate {failed} GPS satellites.")
        if failed < len(valid):
            result["status"] = "cached" if self._error else "ready"
        result["reason"] = " ".join(reasons) or None
        result["passes"].sort(key=lambda item: (not item["ongoing"], item["aos_at"] or now, item["prn"]))
        return result
