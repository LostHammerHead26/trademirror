// Runs before the page is drawn, so it opens in the right colours.
try { const t = localStorage.getItem("tj-theme") || "dark"; if (t !== "auto") document.documentElement.dataset.theme = t; } catch (e) { document.documentElement.dataset.theme = "dark"; }
