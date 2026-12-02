(() => {
  const key = "julco-appearance";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  const valid = value => value === "dark" || value === "light";
  let preference;
  try { preference = localStorage.getItem(key); } catch {}

  function render() {
    const theme = valid(preference) ? preference : system.matches ? "dark" : "light";
    document.documentElement.dataset.theme = theme;
    document.querySelector('meta[name="theme-color"]').content = theme === "dark" ? "#131719" : "#f8f5ee";
    document.querySelectorAll("[data-appearance]").forEach(button => {
      button.setAttribute("aria-pressed", String(theme === button.dataset.appearance));
    });
  }
  render();
  document.addEventListener("DOMContentLoaded", render);
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-appearance]");
    if (!button || !valid(button.dataset.appearance)) return;
    preference = button.dataset.appearance;
    try { localStorage.setItem(key, preference); } catch {}
    render();
  });
  system.addEventListener("change", render);
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) {
      preference = event.newValue;
      render();
    }
  });
})();
