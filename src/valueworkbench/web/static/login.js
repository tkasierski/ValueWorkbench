"use strict";
document.getElementById("f").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const e = document.getElementById("e"), b = ev.target.querySelector("button");
  e.textContent = "";
  b.disabled = true;
  try {
    const r = await fetch("/login", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({password: document.getElementById("p").value})});
    if (r.ok) { location.replace("/"); return; }
    e.textContent = (await r.json()).error || "Couldn't sign in.";
  } catch { e.textContent = "Couldn't reach the server."; }
  b.disabled = false;
});
