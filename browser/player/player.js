"use strict";

const element = (id) => document.getElementById(id);
const media = element("media");
const timeline = element("timeline");
const message = element("message");
const play = element("play");
const mute = element("mute");
const volume = element("volume");
let testing = false;
let ready = false;
const bridge = window.chrome.webview;

function status(text) {
  message.textContent = text;
  message.hidden = !text;
}

function time(seconds) {
  const total = Math.floor(Number.isFinite(seconds) ? seconds : 0);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function update() {
  timeline.value = media.currentTime;
  element("time").value = `${time(media.currentTime)} / ${time(media.duration)}`;
  play.textContent = media.paused ? "▶" : "Ⅱ";
  const action = media.paused ? "Воспроизвести" : "Пауза";
  play.title = action;
  play.setAttribute("aria-label", action);
}

function toggle() {
  if (!ready) return;
  if (media.paused) media.play().catch(() => status("Нажмите кнопку воспроизведения ещё раз."));
  else media.pause();
}

play.addEventListener("click", toggle);
media.addEventListener("click", toggle);
for (const event of ["timeupdate", "play", "pause", "ended"]) media.addEventListener(event, update);
media.addEventListener("playing", () => status(""));
media.addEventListener("error", () => {
  ready = false;
  play.disabled = timeline.disabled = true;
  bridge.postMessage("unsupported");
});
media.addEventListener("loadedmetadata", () => {
  ready = true;
  play.disabled = false;
  timeline.disabled = !Number.isFinite(media.duration);
  timeline.max = media.duration;
  status("");
  update();
  if (testing) {
    const position = media.duration / 2;
    media.addEventListener("seeked", () => {
      if (Math.abs(media.currentTime - position) > 0.15) {
        bridge.postMessage("seek-failed");
        return;
      }
      const start = media.currentTime;
      media.addEventListener("timeupdate", function onTime() {
        if (media.currentTime > start + 0.1) {
          media.removeEventListener("timeupdate", onTime);
          bridge.postMessage("played");
        }
      });
      media.play().catch(() => bridge.postMessage("seek-failed"));
    }, { once: true });
    media.currentTime = position;
  } else {
    media.play().catch(() => {});
  }
});
timeline.addEventListener("input", () => { media.currentTime = Number(timeline.value); });
mute.addEventListener("click", () => {
  media.muted = !media.muted;
  mute.textContent = media.muted ? "◖×" : "◖))";
  mute.setAttribute("aria-label", media.muted ? "Включить звук" : "Выключить звук");
});
volume.addEventListener("input", () => { media.volume = Number(volume.value); });
element("speed").addEventListener("change", (event) => { media.playbackRate = Number(event.target.value); });
element("full").addEventListener("click", () => {
  const change = document.fullscreenElement ? document.exitFullscreen() : element("player").requestFullscreen();
  change.catch(() => {});
});

bridge.addEventListener("message", ({ data }) => {
  if (data.url) {
    testing = data.smoke;
    media.loop = data.loop;
    media.src = data.url;
  } else if (data.waiting || data.error) {
    status(data.waiting || data.error);
  }
});
bridge.postMessage("ready");
