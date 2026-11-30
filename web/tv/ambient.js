/* Muzyczka w tle, grana na żywo przez syntezator przeglądarki, więc działa bez internetu
   i bez plików. W poczekalni gra spokojny podkład, a w trakcie gry podkład z pulsującym basem.
   Przycicha pod lektorem i milknie, gdy ktoś mówi do telefonu, a w „Jaka to melodia” nie gra wcale. */
(function () {
  "use strict";

  var LEVEL = 0.8;
  var UNDER_LECTOR = 0.3;
  var LOOKAHEAD = 0.35;

  /* Akordy i bas w numeracji MIDI (69 = A4), kroki co szesnastkę w takcie 4/4. */
  var MOODS = {
    lobby: {
      bpm: 94,
      chords: [[57, 60, 64, 67], [53, 57, 60, 64], [48, 55, 59, 64], [55, 59, 62, 66]],
      bass: [45, 41, 48, 43],
      bassSteps: [0, 6, 10],
      bassVol: 0.11,
      arpSteps: [0, 3, 6, 8, 11, 14],
      arpOrder: [0, 2, 3, 1, 2, 3],
      arpVol: 0.03,
      arpLength: 0.5,
      hatSteps: [2, 6, 10, 14],
      hatVol: 0.012,
      padVol: 0.028,
      padCutoff: 1300
    },
    game: {
      bpm: 112,
      chords: [[57, 60, 64], [53, 57, 60], [50, 53, 57], [52, 56, 59]],
      bass: [45, 41, 38, 40],
      bassSteps: [0, 2, 4, 6, 8, 10, 12, 14],
      bassVol: 0.09,
      arpSteps: [0, 10],
      arpOrder: [2, 1],
      arpVol: 0.035,
      arpLength: 1.1,
      hatSteps: [2, 6, 10, 14],
      hatVol: 0.014,
      padVol: 0.03,
      padCutoff: 900
    }
  };

  var ctx = null;
  var master = null;
  var padBus = null;
  var hatBus = null;
  var noise = null;
  var timer = null;
  var idleTimer = null;
  var mood = "lobby";
  var step = 0;
  var nextTime = 0;
  var playing = false;
  var ducked = false;

  function midi(n) {
    return 440 * Math.pow(2, (n - 69) / 12);
  }

  function setup() {
    if (ctx) return true;
    ctx = Sound.context();
    if (!ctx) return false;
    master = ctx.createGain();
    master.gain.value = 0;
    master.connect(ctx.destination);
    padBus = ctx.createBiquadFilter();
    padBus.type = "lowpass";
    padBus.frequency.value = MOODS.lobby.padCutoff;
    padBus.connect(master);
    hatBus = ctx.createBiquadFilter();
    hatBus.type = "highpass";
    hatBus.frequency.value = 7000;
    hatBus.connect(master);
    noise = ctx.createBuffer(1, Math.floor(ctx.sampleRate * 0.25), ctx.sampleRate);
    var data = noise.getChannelData(0);
    for (var i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
    return true;
  }

  /* Akord: łagodne wejście i wybrzmienie, dwa lekko rozstrojone głosy na nutę. */
  function pad(freq, at, length, volume) {
    [-4, 4].forEach(function (cents) {
      var osc = ctx.createOscillator();
      var gain = ctx.createGain();
      osc.type = "triangle";
      osc.frequency.value = freq;
      osc.detune.value = cents;
      gain.gain.setValueAtTime(0.0001, at);
      gain.gain.linearRampToValueAtTime(volume, at + 0.35);
      gain.gain.setValueAtTime(volume, at + length - 0.4);
      gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
      osc.connect(gain);
      gain.connect(padBus);
      osc.start(at);
      osc.stop(at + length + 0.05);
    });
  }

  function pluck(type, freq, at, length, volume) {
    var osc = ctx.createOscillator();
    var gain = ctx.createGain();
    osc.type = type;
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.0001, at);
    gain.gain.linearRampToValueAtTime(volume, at + 0.006);
    gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
    osc.connect(gain);
    gain.connect(master);
    osc.start(at);
    osc.stop(at + length + 0.05);
  }

  function hat(at, volume) {
    var source = ctx.createBufferSource();
    var gain = ctx.createGain();
    source.buffer = noise;
    gain.gain.setValueAtTime(volume, at);
    gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.05);
    source.connect(gain);
    gain.connect(hatBus);
    source.start(at);
    source.stop(at + 0.08);
  }

  function schedule() {
    var m = MOODS[mood];
    var sixteenth = 60 / m.bpm / 4;
    while (nextTime < ctx.currentTime + LOOKAHEAD) {
      var bar = Math.floor(step / 16) % m.chords.length;
      var pos = step % 16;
      var chord = m.chords[bar];
      if (pos === 0) {
        for (var i = 0; i < chord.length; i++) pad(midi(chord[i]), nextTime, sixteenth * 16 + 0.3, m.padVol);
      }
      if (m.bassSteps.indexOf(pos) >= 0) {
        pluck("triangle", midi(m.bass[bar]), nextTime, sixteenth * 1.8, m.bassVol);
      }
      var arp = m.arpSteps.indexOf(pos);
      if (arp >= 0) {
        pluck("sine", midi(chord[m.arpOrder[arp] % chord.length] + 12), nextTime, m.arpLength, m.arpVol);
      }
      if (m.hatSteps.indexOf(pos) >= 0) hat(nextTime, m.hatVol);
      nextTime += sixteenth;
      step += 1;
    }
  }

  function fadeTo(value, seconds) {
    var now = ctx.currentTime;
    master.gain.cancelScheduledValues(now);
    master.gain.setValueAtTime(master.gain.value, now);
    master.gain.setTargetAtTime(value, now, seconds / 3);
  }

  function start() {
    if (idleTimer) {
      clearTimeout(idleTimer);
      idleTimer = null;
    }
    if (timer) return;
    nextTime = ctx.currentTime + 0.1;
    step = 0;
    timer = setInterval(schedule, 100);
    schedule();
  }

  function stopSoon() {
    // Po wyciszeniu syntezator przestaje tworzyć nuty, żeby nie obciążać telewizora.
    if (!timer || idleTimer) return;
    idleTimer = setTimeout(function () {
      idleTimer = null;
      if (playing) return;
      clearInterval(timer);
      timer = null;
    }, 2000);
  }

  window.Ambient = {
    /* opts = {on, mood: "lobby" | "game", duck} */
    apply: function (opts) {
      if (!setup()) return;
      var nextMood = MOODS[opts.mood] ? opts.mood : "game";
      if (nextMood !== mood) {
        mood = nextMood;
        // Nowy nastrój zaczyna się od pierwszego taktu.
        step = 0;
        padBus.frequency.setTargetAtTime(MOODS[mood].padCutoff, ctx.currentTime, 0.3);
      }
      var wasPlaying = playing;
      var wasDucked = ducked;
      playing = !!opts.on;
      ducked = !!opts.duck;
      if (playing === wasPlaying && ducked === wasDucked) return;
      if (playing) {
        start();
        fadeTo(LEVEL * (ducked ? UNDER_LECTOR : 1), wasPlaying ? 0.4 : 1.5);
      } else {
        fadeTo(0, 0.6);
        stopSoon();
      }
    }
  };
})();
