// Keypad entry remains available in Chromium kiosk mode.
(() => {
  const dialog = document.createElement("dialog");
  dialog.className = "touch-keyboard";
  dialog.setAttribute("aria-labelledby", "keyboard-title");
  dialog.innerHTML = [
    '<form id="keyboard-form">',
    '<h2 id="keyboard-title">Touch keyboard</h2>',
    '<label for="keyboard-input" id="keyboard-field">Value</label>',
    '<input id="keyboard-input" inputmode="none" autocomplete="off" spellcheck="false">',
    '<div id="keyboard-keys" class="keyboard-keys"></div>',
    '<div class="actions"><button class="secondary" type="button" id="keyboard-cancel">Cancel</button>',
    '<button class="primary" type="submit">Apply</button></div>',
    '</form>',
  ].join("");
  document.body.append(dialog);

  const editor = dialog.querySelector("#keyboard-input");
  const fieldLabel = dialog.querySelector("#keyboard-field");
  const keys = dialog.querySelector("#keyboard-keys");
  const letterRows = ["1234567890", "QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"];
  const symbolRows = ["!@#$%^&*()", "-_+=[]{}\\|", ";:'\"<>,.?/", "~\u0060"];
  let target;
  let opener;
  let upper = true;
  let symbols = false;

  function key(label, action, wide = false) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = wide ? "secondary keyboard-wide" : "secondary";
    button.textContent = label;
    button.addEventListener("click", action);
    return button;
  }

  function insert(text) {
    const start = editor.selectionStart;
    const end = editor.selectionEnd;
    if (editor.maxLength >= 0 && editor.value.length - (end - start) + text.length > editor.maxLength) return;
    editor.setRangeText(text, start, end, "end");
    editor.focus();
  }

  function backspace() {
    const end = editor.selectionEnd;
    const start = editor.selectionStart < end ? editor.selectionStart : Math.max(0, end - 1);
    editor.setRangeText("", start, end, "end");
    editor.focus();
  }

  function drawKeys() {
    const characters = symbols ? symbolRows : letterRows.map(row => upper ? row : row.toLowerCase());
    const rows = characters.map((rowText, index) => {
      const row = document.createElement("div");
      row.className = "keyboard-row";
      for (const character of rowText) row.append(key(character, () => insert(character)));
      if (index === 3) row.append(key("Delete", backspace, true));
      return row;
    });
    const shortcuts = document.createElement("div");
    shortcuts.className = "keyboard-row";
    shortcuts.append(
      key(symbols ? "ABC" : "Symbols", () => { symbols = !symbols; drawKeys(); }, true),
      key(upper ? "Lowercase" : "Uppercase", () => { upper = !upper; symbols = false; drawKeys(); }, true),
      key("Space", () => insert(" "), true),
      ...Array.from(":?,*", character => key(character, () => insert(character))),
    );
    keys.replaceChildren(...rows, shortcuts);
  }

  const editableFields = [
    ["serial-port", "Serial port"],
    ["raw-command", "SCPI command"],
    ["control-token", "Control token"],
  ];
  for (const [id, label] of editableFields) {
    const input = document.getElementById(id);
    const button = key("Keyboard", () => {
      if (input.disabled || input.readOnly) return;
      target = input;
      opener = button;
      editor.type = input.type === "password" ? "password" : "text";
      if (input.maxLength >= 0) editor.maxLength = input.maxLength;
      else editor.removeAttribute("maxlength");
      editor.value = input.value;
      fieldLabel.textContent = label;
      upper = id === "raw-command";
      symbols = false;
      drawKeys();
      dialog.showModal();
      editor.focus();
      editor.select();
    }, true);
    button.classList.add("open-keyboard");
    button.setAttribute("aria-label", "Open touch keyboard for " + label);
    input.insertAdjacentElement("afterend", button);
  }

  keys.addEventListener("pointerdown", event => event.preventDefault());
  dialog.querySelector("#keyboard-cancel").addEventListener("click", () => dialog.close());
  dialog.querySelector("form").addEventListener("submit", event => {
    event.preventDefault();
    target.value = editor.value;
    target.dispatchEvent(new Event("input", {bubbles: true}));
    target.dispatchEvent(new Event("change", {bubbles: true}));
    dialog.close();
  });
  dialog.addEventListener("close", () => {
    editor.value = "";
    opener.focus();
  });
})();
