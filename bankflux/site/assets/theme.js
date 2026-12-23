// Runs before first paint so the saved theme and palette never flash.
(() => {
  const root = document.documentElement;
  const palettes = ["indigo", "ocean", "forest", "coral", "plum"];
  let theme = null;
  let palette = null;
  try {
    theme = localStorage.getItem("bank-flux-theme");
    palette = localStorage.getItem("bank-flux-palette");
  } catch {
    // Storage can be unavailable (private mode); defaults apply.
  }
  const linked = new URLSearchParams(location.search).get("palette");
  root.dataset.palette = [linked, palette].find(value => palettes.includes(value)) ?? "indigo";
  root.dataset.theme = theme ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
})();
