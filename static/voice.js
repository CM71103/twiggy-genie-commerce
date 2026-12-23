function setupVoice(canRecord) {
  const recordButton = el('record-voice');
  const readButton = el('read-voice');
  const message = el('message');
  const recognitionType = window.SpeechRecognition || window.webkitSpeechRecognition;
  const synthesis = window.speechSynthesis;
  const voiceLanguage = () => el('chat-language').value === 'hinglish' ? 'hi-IN' : 'en-IN';
  let latestReply = '';
  let recording;
  let playback;

  function voiceStatus(text) {
    el('voice-status').textContent = text;
    el('voice-status').hidden = !text;
  }

  function stopPlayback() {
    if (!playback) return;
    playback = null;
    synthesis.cancel();
    readButton.textContent = 'Read reply';
    readButton.setAttribute('aria-pressed', 'false');
  }

  function finishRecording(status, focus = true) {
    if (!recording) return;
    const current = recording;
    recording = null;
    clearTimeout(current.idleTimer);
    clearTimeout(current.restartTimer);
    current.engine?.abort();
    recordButton.querySelector('span').textContent = 'Speak';
    recordButton.setAttribute('aria-pressed', 'false');
    if (focus && message.value !== current.original) message.focus();
    voiceStatus(status ?? (message.value !== current.original
      ? 'Review the transcript before sending.'
      : 'No speech was captured. Tap Speak to try again.'));
  }

  function startRecording() {
    const current = {
      original: message.value,
      completed: '',
      sessionText: '',
      language: voiceLanguage()
    };
    recording = current;

    function waitForSpeech(milliseconds) {
      clearTimeout(current.idleTimer);
      current.idleTimer = setTimeout(() => {
        if (recording === current) finishRecording();
      }, milliseconds);
    }

    function startEngine() {
      if (recording !== current) return;
      if (!canRecord()) {
        finishRecording('', false);
        return;
      }
      const engine = new recognitionType();
      current.engine = engine;
      engine.lang = current.language;
      engine.continuous = true;
      engine.interimResults = true;
      const active = () => recording === current && current.engine === engine;
      engine.onspeechstart = () => {
        if (active()) waitForSpeech(25000);
      };
      engine.onspeechend = () => {
        if (active()) waitForSpeech(8000);
      };
      engine.onresult = event => {
        if (!active() || !canRecord()) return;
        current.sessionText = Array.from(event.results, result => result[0].transcript.trim())
          .filter(Boolean).join(' ');
        message.value = [current.original.trimEnd(), current.completed, current.sessionText]
          .filter(Boolean).join(' ').slice(0, message.maxLength > 0 ? message.maxLength : 2500);
        waitForSpeech(8000);
      };
      engine.onerror = event => {
        if (!active() || event.error === 'no-speech') return;
        finishRecording(event.error === 'not-allowed' || event.error === 'service-not-allowed'
          ? 'Microphone access was blocked. Allow microphone access in site settings and try again.'
          : 'Voice input stopped. You can review what was captured or type the rest.');
      };
      engine.onend = () => {
        if (!active()) return;
        current.completed = [current.completed, current.sessionText].filter(Boolean).join(' ');
        current.sessionText = '';
        current.engine = null;
        // Some browsers end recognition during a pause even in continuous mode.
        current.restartTimer = setTimeout(startEngine, 350);
      };
      try {
        engine.start();
      } catch {
        finishRecording('Voice input could not start. You can type your message.');
      }
    }

    recordButton.querySelector('span').textContent = 'Stop';
    recordButton.setAttribute('aria-pressed', 'true');
    voiceStatus('Listening… Pause to think, or tap Stop when you’re finished.');
    waitForSpeech(12000);
    startEngine();
  }

  recordButton.hidden = false;
  recordButton.addEventListener('click', () => {
    if (!recognitionType) {
      voiceStatus('This browser doesn’t support speech input. Try Chrome or use your keyboard’s microphone.');
    } else if (recording) {
      finishRecording();
    } else if (canRecord()) {
      stopPlayback();
      startRecording();
    }
  });

  // Typed edits or a submitted draft end the recording without overwriting the draft.
  message.addEventListener('input', () => finishRecording('', false));
  el('compose').addEventListener('submit', () => finishRecording('', false), {capture: true});

  if (synthesis && 'SpeechSynthesisUtterance' in window) {
    readButton.hidden = false;
    readButton.addEventListener('click', () => {
      if (playback) {
        stopPlayback();
        voiceStatus('');
        return;
      }
      if (!latestReply) return;
      if (recording) finishRecording('', false);
      const text = latestReply.replace(/[*`]/g, '').trim();
      if (!text) return;
      // Short utterances avoid browser limits on long replies. Prefer phrase boundaries.
      const parts = text.match(/[^.!?।;:\n]+[.!?।;:]*|[.!?।;:]+/g) ?? [text];
      const chunks = parts.flatMap(part => part.trim().match(/.{1,105}(?:\s+|$)|.{1,105}/gu) ?? [])
        .map(part => part.trim()).filter(Boolean);
      const current = {language: voiceLanguage(), chunks, index: 0, utterance: null};
      playback = current;
      readButton.textContent = 'Stop reading';
      readButton.setAttribute('aria-pressed', 'true');
      voiceStatus('Reading reply…');

      function readNext() {
        if (playback !== current) return;
        const chunk = current.chunks[current.index++];
        if (!chunk) {
          stopPlayback();
          voiceStatus('');
          return;
        }
        const speech = new SpeechSynthesisUtterance(chunk);
        current.utterance = speech;
        speech.lang = current.language;
        speech.rate = 0.92;
        speech.onend = readNext;
        speech.onerror = event => {
          if (playback !== current) return;
          stopPlayback();
          voiceStatus(['canceled', 'interrupted'].includes(event.error) ? ''
            : 'Reply playback stopped. Tap Read reply to try again.');
        };
        synthesis.speak(speech);
      }
      readNext();
    });
  }

  document.addEventListener('twiggy:reply', ({detail}) => {
    latestReply = typeof detail === 'string' ? detail : '';
    readButton.disabled = !latestReply;
  });

  return function resetVoice() {
    finishRecording('', false);
    stopPlayback();
    latestReply = '';
    readButton.disabled = true;
    voiceStatus('');
  };
}
