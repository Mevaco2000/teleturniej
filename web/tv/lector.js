/* Lektor: czyta pytania na telewizorze.
   Nagranie głosu neuronowego przychodzi z serwera. Gdy serwer go nie ma (brak biblioteki
   edge-tts albo internetu), czyta polski głos wbudowany w przeglądarkę. Bez polskiego głosu
   lektor milczy, bo obcy głos przekręcałby pytania. Gdy gracz mówi do telefonu, lektor milknie
   i nie wraca do przerwanego pytania. */
(function () {
  "use strict";

  var audio = new Audio();
  audio.preload = "auto";
  var synth = window.speechSynthesis || null;
  var current = null;
  var speaking = false;
  var listeners = [];
  var voice = null;
  // Chrome potrafi zgubić wypowiedź bez żadnego odwołania i wtedy nie zgłasza jej końca.
  var utterance = null;

  function setSpeaking(on) {
    if (speaking === on) return;
    speaking = on;
    for (var i = 0; i < listeners.length; i++) listeners[i](on);
  }

  function polishVoice() {
    if (voice || !synth || !synth.getVoices) return voice;
    var best = null;
    var bestScore = -1;
    var voices = synth.getVoices() || [];
    for (var i = 0; i < voices.length; i++) {
      var v = voices[i];
      var lang = String(v.lang || "").toLowerCase();
      if (lang.indexOf("pl") !== 0) continue;
      var name = String(v.name || "");
      var score = 1;
      if (/Marek/i.test(name)) score += 4;
      if (/Natural|Neural|Online/i.test(name)) score += 3;
      if (/Google/i.test(name)) score += 2;
      if (score > bestScore) {
        best = v;
        bestScore = score;
      }
    }
    voice = best;
    return voice;
  }

  if (synth && synth.addEventListener) {
    synth.addEventListener("voiceschanged", function () { voice = null; });
  }

  function speakBrowser(item) {
    var v = polishVoice();
    if (!v || !window.SpeechSynthesisUtterance) return;
    var u = new SpeechSynthesisUtterance(item.text);
    u.voice = v;
    u.lang = v.lang || "pl-PL";
    u.rate = 1.05;
    u.onstart = function () { if (current === item.id) setSpeaking(true); };
    u.onend = u.onerror = function () { if (current === item.id) setSpeaking(false); };
    utterance = u;
    synth.cancel();
    synth.speak(u);
  }

  function playFile(item) {
    var fellBack = false;
    function fallback() {
      if (fellBack || current !== item.id) return;
      fellBack = true;
      setSpeaking(false);
      speakBrowser(item);
    }
    audio.onplaying = function () { if (current === item.id) setSpeaking(true); };
    audio.onended = function () { if (current === item.id) setSpeaking(false); };
    // Serwer odpowiada 404, gdy nie ma nagrania: wtedy czyta przeglądarka.
    audio.onerror = fallback;
    audio.src = item.src;
    var result = audio.play();
    if (result && result.catch) {
      result.catch(function (err) {
        // Zablokowany dźwięk albo przerwanie kolejnym pytaniem to nie powód, by czytać drugi raz.
        if (err && (err.name === "NotAllowedError" || err.name === "AbortError")) return;
        fallback();
      });
    }
  }

  function stop() {
    audio.onplaying = audio.onended = audio.onerror = null;
    try { audio.pause(); } catch (e) { /* już zatrzymane */ }
    if (audio.getAttribute("src")) {
      audio.removeAttribute("src");
      try { audio.load(); } catch (e) { /* j.w. */ }
    }
    if (synth && (synth.speaking || synth.pending)) synth.cancel();
    utterance = null;
    setSpeaking(false);
  }

  window.Lector = {
    /* say = {id, text, src} albo null; hush: ktoś mówi właśnie do telefonu. */
    apply: function (say, hush) {
      if (!say) {
        if (current !== null) {
          stop();
          current = null;
        }
        return;
      }
      if (say.id === current) {
        if (hush && speaking) stop();
        return;
      }
      stop();
      current = say.id;
      if (hush) return;
      if (say.src) playFile(say); else speakBrowser(say);
    },

    /* Po odblokowaniu dźwięku bieżące pytanie zostanie przeczytane od początku. */
    reset: function () {
      stop();
      current = null;
    },

    speaking: function () { return speaking; },

    onChange: function (fn) { listeners.push(fn); }
  };
})();
