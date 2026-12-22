function setupVoice(canRecord) {
  let latestReply = '';
  const recognitionType = window.SpeechRecognition || window.webkitSpeechRecognition;
  let recognition;
  const voiceLanguage = () => el('chat-language').value === 'hinglish' ? 'hi-IN' : 'en-IN';
  const voiceStatus = message => {
    el('voice-status').textContent = message;
    el('voice-status').hidden = !message;
  };

  el('record-voice').hidden = false;
  if (!recognitionType) {
    el('record-voice').addEventListener('click', () =>
      voiceStatus('This browser doesn’t support speech input. Try Chrome or use your keyboard’s microphone.'));
  } else {
    el('record-voice').addEventListener('click', () => {
      if (!canRecord()) return;
      if (recognition) {
        recognition.stop();
        return;
      }
      recognition = new recognitionType();
      recognition.lang = voiceLanguage();
      recognition.onresult = event => {
        if (!canRecord()) return;
        el('message').value = event.results[0][0].transcript;
        el('message').focus();
        voiceStatus('Review the transcript before sending.');
      };
      recognition.onerror = event => {
        voiceStatus(event.error === 'not-allowed'
          ? 'Microphone access was blocked. Allow microphone access in site settings and try again.'
          : 'Voice input is unavailable. You can type your message.');
      };
      recognition.onend = () => {
        recognition = null;
        el('record-voice').querySelector('span').textContent = 'Speak';
        el('record-voice').setAttribute('aria-pressed', 'false');
        if (el('voice-status').textContent === 'Listening…') voiceStatus('');
      };
      try {
        recognition.start();
        el('record-voice').querySelector('span').textContent = 'Stop';
        el('record-voice').setAttribute('aria-pressed', 'true');
        voiceStatus('Listening…');
      } catch {
        recognition = null;
        voiceStatus('Voice input could not start. You can type your message.');
      }
    });
  }

  if ('speechSynthesis' in window && 'SpeechSynthesisUtterance' in window) {
    el('read-voice').hidden = false;
    el('read-voice').addEventListener('click', () => {
      if (!latestReply) return;
      if (speechSynthesis.speaking) {
        speechSynthesis.cancel();
        return;
      }
      const speech = new SpeechSynthesisUtterance(latestReply.replace(/[*`]/g, ''));
      speech.lang = voiceLanguage();
      speech.onerror = event => {
        if (!['canceled', 'interrupted'].includes(event.error)) voiceStatus('Reply playback is unavailable in this browser.');
      };
      speechSynthesis.speak(speech);
    });
  }

  document.addEventListener('twiggy:reply', ({detail}) => {
    latestReply = detail;
    el('read-voice').disabled = !detail;
  });

  return function resetVoice() {
    recognition?.abort();
    window.speechSynthesis?.cancel();
    latestReply = '';
    el('read-voice').disabled = true;
    voiceStatus('');
  };
}
