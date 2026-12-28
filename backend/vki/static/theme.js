"use strict";

(() => {
  const storageKey = "vki.theme";
  const options = ["system", "light", "dark"];
  const root = document.documentElement;

  function apply(value) {
    if (value === "system") delete root.dataset.theme;
    else root.dataset.theme = value;
  }

  let theme = "system";
  try {
    const stored = localStorage.getItem(storageKey);
    if (options.includes(stored)) theme = stored;
  } catch {
    // The picker still works for this page if browser storage is blocked.
  }
  apply(theme);

  document.addEventListener("DOMContentLoaded", () => {
    const picker = document.querySelector("#theme-picker");
    picker.value = theme;
    picker.addEventListener("change", () => {
      apply(picker.value);
      try {
        localStorage.setItem(storageKey, picker.value);
      } catch {
        // Keep applying the selection for the current page.
      }
    });
  });
})();
