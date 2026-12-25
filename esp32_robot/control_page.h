// The web page you see on your phone. (This is HTML, CSS and JavaScript, not C++.)
#pragma once
const char CONTROL_PAGE[] = R"page(<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Jarvis robot</title>
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<style>
  body{margin:0;padding:10px;background:#0d1117;color:#e6edf3;font-family:system-ui,sans-serif;
       text-align:center;-webkit-user-select:none;user-select:none}
  img{width:100%;max-width:480px;min-height:120px;background:#161b22;border-radius:12px}
  #status{height:1.4em;margin:6px;color:#7d8590}
  .pad{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;max-width:330px;margin:auto}
  .row{display:flex;gap:8px;max-width:330px;margin:10px auto}
  button{flex:1;min-height:48px;border:0;border-radius:12px;background:#21303f;color:#fff;
         font-size:16px;touch-action:none;-webkit-touch-callout:none}
  .pad button{height:72px;font-size:28px}
  button:active,button.on{background:#1f6feb}
  #stop{background:#c93c37;font-size:18px}
</style></head><body>
<img id="video" alt="Camera">
<div id="status">Hold an arrow or W A S D to drive</div>
<div class="pad">
  <span></span><button data-hold="FORWARD_0.5" aria-label="Forward">&#9650;</button><span></span>
  <button data-hold="LEFT_130" aria-label="Left">&#9664;</button>
  <button id="stop">STOP</button>
  <button data-hold="RIGHT_130" aria-label="Right">&#9654;</button>
  <span></span><button data-hold="BACK_0.5" aria-label="Back">&#9660;</button><span></span>
</div>
<div class="row"><button data-tap="SPEED_1">1</button><button data-tap="SPEED_2">2</button>
  <button data-tap="SPEED_3">3</button><button data-tap="SPEED_4">4</button></div>
<div class="row"><button data-tap="SOUND_beep">Horn</button>
  <button data-tap="SOUND_happy">Happy</button><button data-tap="SOUND_tune">Tune</button></div>
<script>
const statusText = document.getElementById("status");
document.getElementById("video").src = "http://" + location.hostname + ":81/stream";

let held = null;       // the arrow being held right now
let keysDown = [];     // driving keys held on a keyboard, newest last
let taps = [];         // other buttons waiting to be sent
const wait = ms => new Promise(done => setTimeout(done, ms));

async function send(command) {
  try {
    const answer = await fetch("/cmd?c=" + command, {signal: AbortSignal.timeout(2000)});
    statusText.textContent = answer.ok ? command.replace("_", " ") : "Robot said no";
  } catch { statusText.textContent = "Can't reach the robot"; }
}

// Sends ONE command at a time, so STOP can never overtake or be overtaken by a move.
// Each move only lasts about half a second, so if the phone disappears the robot stops.
async function run() {
  let moving = false;
  while (true) {
    if (taps.length) await send(taps.shift());
    else if (held) { moving = true; await send(held); await wait(150); }
    else if (moving) { moving = false; await send("STOP"); }
    else await wait(20);
  }
}
run();

function release() {
  held = null;
  keysDown = [];
  document.querySelectorAll(".on").forEach(b => b.classList.remove("on"));
}
document.querySelectorAll("[data-hold]").forEach(b => {
  b.onpointerdown = e => { e.preventDefault(); release(); held = b.dataset.hold; b.classList.add("on"); };
});
["pointerup", "pointercancel", "blur"].forEach(name => addEventListener(name, release));
document.addEventListener("visibilitychange", release);
document.querySelectorAll("[data-tap]").forEach(b => b.onclick = () => taps.push(b.dataset.tap));
document.getElementById("stop").onpointerdown = () => { release(); taps = ["STOP"]; };

// Keyboard: WASD or arrows drive, Space stops, 1-4 set the speed, H is the horn.
const DRIVE_KEYS = {KeyW: "FORWARD_0.5", KeyS: "BACK_0.5", KeyA: "LEFT_130", KeyD: "RIGHT_130",
  ArrowUp: "FORWARD_0.5", ArrowDown: "BACK_0.5", ArrowLeft: "LEFT_130", ArrowRight: "RIGHT_130"};
const TAP_KEYS = {Digit1: "SPEED_1", Digit2: "SPEED_2", Digit3: "SPEED_3", Digit4: "SPEED_4", KeyH: "SOUND_beep"};
function useKeys() {   // the newest key still held wins
  held = DRIVE_KEYS[keysDown[keysDown.length - 1]] || null;
  document.querySelectorAll("[data-hold]").forEach(b => b.classList.toggle("on", b.dataset.hold === held));
}
addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const known = e.code === "Space" || DRIVE_KEYS[e.code] || TAP_KEYS[e.code];
  if (!known) return;
  e.preventDefault();
  if (e.repeat) return;
  if (e.code === "Space") { release(); taps = ["STOP"]; }
  else if (TAP_KEYS[e.code]) taps.push(TAP_KEYS[e.code]);
  else { keysDown = keysDown.filter(k => k !== e.code).concat(e.code); useKeys(); }
});
addEventListener("keyup", e => {
  if (!keysDown.includes(e.code)) return;
  keysDown = keysDown.filter(k => k !== e.code);
  useKeys();
});
addEventListener("contextmenu", e => e.preventDefault());
</script></body></html>)page";
