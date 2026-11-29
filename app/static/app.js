'use strict';
const root = document.querySelector('#app');
const dialog = document.querySelector('#dialog');
const dialogContent = document.querySelector('#dialogContent');
let care = {
  plan: null,
  items: []
};
let patient = {
  items: []
};
let route = '',
  generation = 0,
  noticeTimer, playing = null,
  readPending = false;
const reviewDrafts = new Map();
const BrowserSpeech = window.SpeechRecognition || window.webkitSpeechRecognition;
const MIC_LABEL = '🎤 बोलिए · Ask by voice';
let speechLang = localStorage.speechLang || 'hi-IN',
  listening = null;
let assist = {
    voice_enabled: false,
    medicines: [],
    questions: [],
    notes: []
  },
  qa = null,
  rec = null;
let lastSignature = '',
  preview = new Set();
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;'
} [char]));
const timeFmt = date => new Intl.DateTimeFormat('en-IN', {
  day: 'numeric',
  month: 'short',
  hour: 'numeric',
  minute: '2-digit'
}).format(new Date(date));
const hiTime = date => new Intl.DateTimeFormat('hi-IN', {
  day: 'numeric',
  month: 'short',
  hour: 'numeric',
  minute: '2-digit'
}).format(new Date(date));

function notify(message, error = false) {
  const notice = document.querySelector('#notice');
  notice.textContent = message;
  notice.classList.toggle('notice-error', error);
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => notice.textContent = '', 6500);
}
async function request(path, options = {}) {
  const response = await fetch(path, {
    cache: 'no-store',
    ...options
  });
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Please check the entered fields.');
  return body;
}
const post = (path, payload) => request(path, {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json'
  },
  body: JSON.stringify(payload)
});

function modal(html) {
  dialogContent.innerHTML = html;
  if (!dialog.open) dialog.showModal();
}

function stopVoice() {
  if (playing) {
    playing.audio.pause();
    if (playing.audio.src.startsWith('blob:')) URL.revokeObjectURL(playing.audio.src);
    playing.button.textContent = playing.label;
    playing = null;
  }
}
async function play(url, button) {
  const same = playing && playing.button === button;
  stopVoice();
  if (same) return;
  const audio = new Audio(url);
  const label = button.textContent;
  playing = {
    audio,
    button,
    label
  };
  button.textContent = '■';
  audio.onended = () => {
    if (playing?.audio === audio) stopVoice();
  };
  try {
    await audio.play();
  } catch {
    if (playing?.audio === audio) stopVoice();
    throw new Error('Playback unavailable. Refresh the plan and try again.');
  }
}

function navigate(to) {
  if (location.hash !== '#' + to) location.hash = to;
  else load();
}

function wave() {
  return Array.from({
    length: 58
  }, (_, i) => {
    const height = 6 + Math.abs(Math.sin(i * .26) * Math.cos(i * .47)) * 65;
    return '<i style="height:' + height.toFixed(0) + 'px"></i>';
  }).join('');
}

function home() {
  root.innerHTML = `<section class="hero"><div class="hero-copy"><p class="eyebrow">Family care desk</p>
    <h1>Medicine instructions,<br><em>in your language.</em></h1>
    <p class="sub">Check the prescription once. Then ask out loud in English, Hindi or Punjabi, and hear the answer in the same language.</p></div>
    <div class="voice-art"><div class="kicker">Voice preview · आवाज़</div><div class="soundwave" aria-hidden="true">${wave()}</div>
    <div class="voice-row"><div><strong lang="hi">सुनो दवाई</strong><small>Listen to the welcome message</small></div><button class="circle" data-act="welcome" aria-label="Play or stop Hindi welcome">▶︎</button></div></div></section>
    <div class="section-head"><h2>Choose a prescription</h2></div>
    ${(!care.live_enabled && !care.voice_enabled)?'<p class="callout demo-banner"><strong>Demo mode · no API keys set.</strong> The fictional demo prescription, questions in English, Hindi and Punjabi, and the built-in voice all work. Photo upload and Sarvam voice switch on when keys are added.</p>':''}
    <div class="choices"><button class="choice" data-act="demo"><span class="tile" aria-hidden="true">℞</span><span><strong>Try the demo prescription</strong><small>Fictional · works with no keys</small></span><span class="arrow">→</span></button>
    <button class="choice" data-act="upload"><span class="tile" aria-hidden="true">↑</span><span><strong>Upload a prescription photo</strong><small>JPG, PNG or WebP · Read with Gemini, then you check it</small></span><span class="arrow">→</span></button></div>
    ${care.plan ? '<div class="current"><button class="link" data-act="resume">Resume current review →</button></div>':''}
    <p class="foot">Prototype for fictional or de-identified prescriptions. Reminders appear while patient view is open.</p>`;
}

function localInput(value) {
  const date = value ? new Date(value) : new Date();
  if (!value) date.setHours(8, 0, 0, 0);
  return new Date(date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function entry(row, index) {
  const e = row.evidence,
    id = row.id;
  const flagged = row.reasons.length > 0,
    open = flagged && !row.clarification;
  const who = {
    doctor: 'डॉक्टर · Doctor',
    pharmacist: 'फार्मासिस्ट · Pharmacist',
    caregiver: 'देखभाल करने वाले · Caregiver'
  } [row.clarified_by];
  const clarified = row.clarification ? `<div class="callout ok"><strong>Clarified by ${who} · ${timeFmt(row.clarified_at)}</strong><p lang="hi">${escapeHTML(row.clarification)}</p>${row.status==='draft'?`<button type="button" class="link tiny" data-act="clarify" data-id="${id}">Change</button>`:''}</div>` : '';
  const badge = row.status === 'approved' ? 'Confirmed' : row.status === 'held' ? 'On hold' : open ? 'Unclear' : row.clarification ? 'Clarified · check wording' : 'Needs review';
  const changeButton = (action, label) => `<button type="button" class="quiet" data-act="${action}" data-id="${id}">${label}</button>`;
  let body;
  if (row.status === 'approved') {
    body = `${clarified}<p>${escapeHTML(row.spoken)}</p><p class="foot">Reminder · ${timeFmt(row.scheduled)}</p>
      ${row.taken_at?'<p class="success">Response recorded</p>':`<div class="actions">${changeButton('edit','Edit confirmed entry')}</div>`}`;
  } else if (row.status === 'held' || open) {
    const why = flagged ? `<ul class="reasons">${row.reasons.map(r=>`<li>${escapeHTML(r)}</li>`).join('')}</ul>` : '';
    body = `<div class="callout"><strong>Ask a pharmacist or prescriber</strong><p>${flagged?'The source needs clarification:':'You flagged this instruction for clarification.'}</p>${why}<p>Ask them, then add their answer here. This entry stays out of the patient plan until then.</p></div>
      <div class="actions"><button type="button" class="btn" data-act="clarify" data-id="${id}">Add the clarification</button>${row.status!=='held'?changeButton('hold','Flag for clarification'):flagged?'':changeButton('edit','Return to review')}</div>`;
  } else {
    body = `${clarified}<form class="approval" data-id="${id}"><label class="field">Words the patient will hear · any language (optional)
      <textarea maxlength="500" name="spoken" placeholder="Optional. English, Hindi, Gujarati, Marathi… Leave empty to speak the prescription and clarification exactly as written.">${escapeHTML(row.spoken)}</textarea></label>
      <p class="tiny muted">${row.default_spoken?'If you leave it empty, the patient will hear this, in the language chosen below: <q>'+escapeHTML(row.default_spoken)+'</q>':'Nothing is stored to speak yet. Type the words or add a clarification.'}</p>
      <label class="field">Language of the voice
      <select name="language"><option value="auto">Detect from the words (English if left empty)</option><option value="hi">हिन्दी · Hindi</option><option value="en">English</option><option value="gu">ગુજરાતી · Gujarati</option><option value="mr">मराठी · Marathi</option><option value="pa">ਪੰਜਾਬੀ · Punjabi</option><option value="ta">தமிழ் · Tamil</option><option value="te">తెలుగు · Telugu</option><option value="kn">ಕನ್ನಡ · Kannada</option><option value="ml">മലയാളം · Malayalam</option><option value="bn">বাংলা · Bengali</option><option value="od">ଓଡ଼ିଆ · Odia</option></select></label>
      <button class="link tiny" type="button" data-act="draftVoice" data-id="${id}">Listen to draft wording</button>
      <label class="field">One-time reminder · local time<input type="datetime-local" name="scheduled" required value="${row.scheduled?localInput(row.scheduled):''}"></label>
      <label class="check"><input type="checkbox" required name="checked">I checked the name, strength, wording and reminder time against the source.</label>
      <div class="actions"><button class="btn" type="submit">Confirm for patient</button>${changeButton('hold','Ask pharmacist / doctor')}</div></form>`;
  }
  return `<article class="panel" data-entry="${id}"><div class="row"><p class="entry-num">Entry ${String(index+1).padStart(2,'0')}</p><span class="status ${open?'unclear':row.status}">${badge}</span></div>
    <h3 class="entry-heading">${escapeHTML(e.raw_name || 'Unreadable name')} ${escapeHTML(e.raw_strength || '')}</h3>
    <div class="quote">${escapeHTML(e.raw_line)} <button class="link tiny" data-act="crop" data-id="${id}">View source</button></div>${body}</article>`;
}

function reviewScreen() {
  if (!care.plan) return home();
  const confirmed = care.items.filter(r => r.status === 'approved').length;
  root.innerHTML = `<button class="link back" data-act="home">← Care desk</button><p class="eyebrow">Caregiver review</p><h1>Check the prescription</h1>
    <p class="sub">Compare each line with the original before it reaches the patient.</p>
    <div class="review-grid"><aside class="panel source"><div class="row"><h3>Original prescription</h3><span class="status">Uploaded photo</span></div>
    <button class="orig-image" data-act="source" aria-label="Enlarge prescription"><img src="/api/source?p=${care.plan.id}" alt="Prescription under review"></button><small class="muted">Tap the image to enlarge</small>
    <div class="section-head"><strong>${confirmed} of ${care.items.length} confirmed</strong></div><button class="btn" data-act="patient">Open patient view →</button></aside>
    <div>${care.items.map(entry).join('')}</div></div>`;
  for (const form of root.querySelectorAll('.approval')) {
    const row = care.items.find(item => item.id === form.dataset.id);
    const draft = reviewDrafts.get(row.id);
    if (draft?.version === row.version) {
      form.elements.spoken.value = draft.spoken;
      form.elements.language.value = draft.language || 'auto';
      form.elements.scheduled.value = draft.scheduled;
      form.elements.checked.checked = draft.checked;
    }
  }
  for (const id of reviewDrafts.keys()) {
    if (!care.items.some(item => item.id === id && item.status === 'draft')) reviewDrafts.delete(id);
  }

}

function patientScreen() {
  root.innerHTML = `<div class="patient-title"><p class="eyebrow">Patient view · मरीज़</p><h1 lang="hi">मेरी दवाई</h1><p class="sub">Your confirmed instructions · One-time reminders</p></div>
    ${askPanel()}
    <div class="patient-list">${patient.items.length?patient.items.map(patientCard).join(''):`<div class="panel"><h3 lang="hi">अभी कोई निर्देश उपलब्ध नहीं है।</h3><p class="sub">The caregiver can confirm a prescription to add instructions here.</p><button class="btn current" data-act="resume">Go to caregiver view</button></div>`}
    <p class="foot">इस पेज को खुला रखें। Keep this view open for reminders. “Taken” records your response.</p></div>`;
}

function isDue(row) {
  return Date.parse(row.snooze_until || row.scheduled) <= Date.now();
}

function patientCard(row) {
  const due = isDue(row),
    open = preview.has(row.id) || due;
  let reminder;
  if (row.taken_at) reminder = `<p class="success" lang="hi">✓ ले ली · ${hiTime(row.taken_at)}</p><small>Marked taken</small>`;
  else if (open) reminder = `<div class="reminder"><p lang="hi">${due?'दवाई की याद दिलाने का समय':'रिमाइंडर का पूर्वावलोकन'}</p><small>${due?'Scheduled reminder':'Preview · responses open at the scheduled time'}</small>
    ${due?`<div class="actions"><button class="btn" data-act="taken" data-id="${row.id}">ले ली · Taken</button><button class="quiet" data-act="snooze" data-id="${row.id}">बाद में · 10 min</button></div>`:''}</div>`;
  else reminder = `<p class="time-label">${row.snooze_until?'Snoozed until '+timeFmt(row.snooze_until):'Upcoming reminder'}</p><button class="link" data-act="preview" data-id="${row.id}">Preview reminder</button>`;
  return `<article class="patient-card"><div class="row"><span class="status approved">✓ Confirmed</span><span class="time-label">${timeFmt(row.scheduled)}</span></div>
    <h2>${escapeHTML(row.spoken)}</h2><button class="btn listen" data-act="listen" data-id="${row.id}" aria-label="Listen to Hindi instruction">▶︎ सुनो · Listen</button><div class="current">${reminder}</div></article>`;
}

function signature() {
  return JSON.stringify(patient) + patient.items.map(isDue).join(',');
}
async function load() {
  const seq = ++generation;
  stopVoice();
  cancelRecording();
  preview.clear();
  if (dialog.open) dialog.close();
  route = location.hash.slice(1) || 'home';
  const patientMode = route === 'patient';
  document.querySelector('#navCare').classList.toggle('active', !patientMode);
  document.querySelector('#navPatient').classList.toggle('active', patientMode);
  try {
    const [result, helper] = await Promise.all([request(patientMode ? '/api/patient' : '/api/review'), patientMode ? request('/api/assistant') : null]);
    if (seq !== generation) return;
    if (patientMode) {
      patient = result;
      assist = helper;
      lastSignature = signature();
      patientScreen();
    } else {
      care = result;
      route === 'review' ? reviewScreen() : home();
    }
    window.scrollTo(0, 0);
  } catch (e) {
    if (seq === generation) root.innerHTML = `<div class="panel"><h2>Couldn’t open the plan</h2><p>${escapeHTML(e.message)}</p><button class="link" data-act="reload">Try again</button></div>`;
  }
}
async function refreshPatient() {
  if (route !== 'patient' || readPending || document.hidden || rec || listening) return;
  const seq = generation;
  readPending = true;
  try {
    const result = await request('/api/patient');
    if (seq !== generation) return;
    patient = result;
    const next = signature();
    if (next !== lastSignature) {
      stopVoice();
      lastSignature = next;
      patientScreen();
    }
  } finally {
    readPending = false;
  }
}

function answerBlock() {
  if (!qa) return '';
  return `<div class="quote"><small>${qa.live?'सुन रहा हूँ · Listening…':'आपने कहा · What I heard'}</small><br><strong lang="hi">${escapeHTML(qa.transcript)}</strong></div>
    ${qa.thinking?'<p class="muted">जवाब ढूँढ रहा हूँ… · Finding the answer…</p>':`${qa.notice?'<p class="callout">'+escapeHTML(qa.notice)+'</p>':''}<p class="answer">${escapeHTML(qa.answer)}</p>`}${qa.audio?'<button class="btn listen" data-act="replay">▶︎ फिर से सुनो · Play again</button>':''}`;
}

function askPanel() {
  const voice = assist.voice_enabled,
    browser = !voice && !!BrowserSpeech,
    open = assist.questions.filter(q => !q.answered);
  const title = id => assist.medicines.find(m => m.id === id)?.title;
  return `<section class="panel ask"><p class="eyebrow">आवाज़ से पूछें · Ask by voice</p><h2 lang="hi">अपनी दवाई के बारे में पूछिए</h2>
    <p class="sub" lang="hi">जैसे: “पैरासिटामोल कब लेनी है?” · “सुबह कौन सी दवाई लेनी है?”</p>
    ${browser?`<div class="langs" role="group" aria-label="Language you will speak">${[['en-IN','English'],['hi-IN','हिन्दी'],['pa-IN','ਪੰਜਾਬੀ']].map(([c,l])=>`<button type="button" class="chip ${c===speechLang?'active':''}" data-act="speechLang" data-lang="${c}">${l}</button>`).join('')}</div>`:''}
    <button class="btn mic" data-act="mic" ${voice||browser?'':'disabled'}>${rec?.purpose==='ask'||listening?'■ रोकें · Stop':MIC_LABEL}</button>
    <p class="tiny muted">${voice?'Your voice is sent to Sarvam AI to understand it.':browser?'Your browser’s own speech recognition turns your voice into text (Chrome sends it to Google). Pick the language you will speak.':'Voice needs Chrome or Edge, or a SARVAM_API_KEY. You can type your question below.'} Answers only repeat what is written on your prescription or what a doctor, pharmacist or caregiver told you.</p>
    <div id="qa" aria-live="polite">${answerBlock()}</div>
    <details ${voice||browser?'':'open'}><summary class="link tiny">लिखकर पूछें · Type instead</summary>
    <form id="askForm" class="inline-form"><input name="text" required maxlength="500" lang="hi" autocomplete="off" placeholder="अपना सवाल लिखिए"><button class="btn" type="submit">पूछें</button></form></details>
    ${open.length?`<div class="section-head"><strong lang="hi">डॉक्टर से पूछने के सवाल · Ask your doctor</strong></div>${open.map(q=>`<div class="quote">${escapeHTML(q.text)}${q.line_id&&title(q.line_id)?' <small>· '+escapeHTML(title(q.line_id))+'</small>':''} <button class="link tiny" data-act="addNote" data-id="${q.id}">जवाब जोड़ें · Add the answer</button></div>`).join('')}`:''}
    ${assist.notes.length?`<div class="section-head"><strong lang="hi">जोड़े गए जवाब · Confirmed answers</strong></div>${assist.notes.map(n=>`<div class="quote"><span lang="hi">${escapeHTML(n.text)}</span><br><small>${escapeHTML(n.source_hi)} · ${escapeHTML(assist.medicines.find(m=>m.id===n.line_id)?.title||'')}</small></div>`).join('')}`:''}
  </section>`;
}

function playBase64(b64, button) {
  const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  return play(URL.createObjectURL(new Blob([bytes], {
    type: 'audio/wav'
  })), button);
}
async function startRecording(purpose) {
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) throw new Error('This browser cannot record. Please type instead.');
  if (!localStorage.sarvamOk) {
    if (!window.confirm('Your voice will be sent to Sarvam AI to understand it. Continue?')) return;
    localStorage.sarvamOk = '1';
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: true
    });
  } catch {
    throw new Error('Microphone is blocked. Allow it in the browser, or type instead.');
  }
  const recorder = new MediaRecorder(stream),
    chunks = [];
  recorder.ondataavailable = e => chunks.push(e.data);
  const done = new Promise(resolve => recorder.onstop = () => resolve(new Blob(chunks, {
    type: recorder.mimeType || 'audio/webm'
  })));
  stopVoice();
  recorder.start();
  rec = {
    purpose,
    recorder,
    stream,
    done,
    timer: setTimeout(() => document.querySelector('[data-act=' + (purpose === 'ask' ? 'mic' : 'noteMic') + ']')?.click(), 25000)
  };
}
function cancelRecording() {
  if (listening) {
    listening.abort();
    listening = null;
  }
  if (!rec) return;
  clearTimeout(rec.timer);
  rec.recorder.stop();
  rec.stream.getTracks().forEach(t => t.stop());
  rec = null;
}
async function toWav(blob) {
  const context = new(window.AudioContext || window.webkitAudioContext)();
  const decoded = await context.decodeAudioData(await blob.arrayBuffer());
  context.close();
  const offline = new OfflineAudioContext(1, Math.max(1, Math.ceil(decoded.duration * 16000)), 16000);
  const source = offline.createBufferSource();
  source.buffer = decoded;
  source.connect(offline.destination);
  source.start();
  const samples = (await offline.startRendering()).getChannelData(0);
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const tag = (at, text) => [...text].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  tag(0, 'RIFF');
  view.setUint32(4, 36 + samples.length * 2, true);
  tag(8, 'WAVEfmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, 16000, true);
  view.setUint32(28, 32000, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  tag(36, 'data');
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((v, i) => view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, v)) * 0x7fff, true));
  return new Blob([view], {
    type: 'audio/wav'
  });
}
async function stopRecording() {
  const r = rec;
  rec = null;
  clearTimeout(r.timer);
  r.recorder.stop();
  r.stream.getTracks().forEach(t => t.stop());
  const recorded = await r.done;
  const form = new FormData();
  try {
    form.append('audio', await toWav(recorded), 'voice.wav');
  } catch {
    const type = recorded.type.split(';')[0] || 'audio/webm';
    form.append('audio', new Blob([recorded], {
      type
    }), 'voice.' + (type.includes('mp4') ? 'mp4' : type.includes('ogg') ? 'ogg' : 'webm'));
  }
  return form;
}
async function showAnswer(reply) {
  qa = {
    transcript: reply.transcript,
    answer: reply.answer,
    audio: reply.audio_b64,
    notice: reply.translated ? '' : 'Your language is not available right now, so this answer is in English.'
  };
  assist = await request('/api/assistant');
  patientScreen();
  if (reply.audio_b64) try {
    await playBase64(reply.audio_b64, document.querySelector('[data-act=replay]'));
  } catch {
    /* autoplay can be blocked: the replay button still works */
  }
}
function showLive(text) {
  qa = {
    transcript: text,
    answer: '',
    audio: null,
    live: true
  };
  const area = document.querySelector('#qa');
  if (area) area.innerHTML = answerBlock();
}

function recognise(button, onText, idleLabel) {
  /* The browser's own speech recognition: no key, no server. Shows words as they are spoken. */
  if (listening) {
    listening.stop();
    return;
  }
  if (!BrowserSpeech) throw new Error('This browser has no speech recognition. Use Chrome or Edge, or type instead.');
  stopVoice();
  const r = new BrowserSpeech();
  r.lang = speechLang;
  r.interimResults = true;
  r.continuous = false;
  let heard = '';
  r.onresult = e => {
    heard = Array.from(e.results).map(x => x[0].transcript).join(' ');
    onText(heard, false);
  };
  r.onerror = e => {
    if (!['no-speech', 'aborted'].includes(e.error)) notify(e.error === 'not-allowed' ? 'Microphone is blocked. Allow it in the browser, or type instead.' : 'Speech recognition stopped (' + e.error + '). Please try again or type.', true);
  };
  r.onend = async () => {
    listening = null;
    button.textContent = idleLabel;
    if (!heard.trim()) return notify('I could not hear that. Please try again.', true);
    try {
      await onText(heard.trim(), true);
    } catch (err) {
      notify(err.message, true);
    }
  };
  listening = r;
  r.start();
  button.textContent = '■ रोकें · Stop';
}

function browserAsk(button) {
  recognise(button, async (text, final) => {
    const typed = document.querySelector('#askForm input');
    if (typed) typed.value = text;
    if (!final) return showLive(text);
    qa = {
      transcript: text,
      answer: '',
      audio: null,
      thinking: true
    };
    document.querySelector('#qa').innerHTML = answerBlock();
    try {
      await showAnswer(await post('/api/ask', {
        text,
        language: speechLang
      }));
    } finally {
      if (qa?.thinking) {
        qa.thinking = false;
        qa.answer = 'Could not get an answer. Please try again.';
        const area = document.querySelector('#qa');
        if (area) area.innerHTML = answerBlock();
      }
    }
  }, MIC_LABEL);
}

function browserDictate(button) {
  const box = button.closest('form').elements.text,
    idle = button.textContent;
  recognise(button, (text, final) => {
    box.value = text;
    if (final) box.dispatchEvent(new Event('input', {
      bubbles: true
    }));
  }, idle);
}
async function micAsk(button) {
  if (!assist.voice_enabled) return browserAsk(button);
  if (!rec) {
    await startRecording('ask');
    if (rec) button.textContent = '■ रोकें · Stop';
    return;
  }
  button.textContent = 'सुन रहा हूँ… · Listening…';
  try {
    const heard = await request('/api/transcribe', {
      method: 'POST',
      body: await stopRecording()
    });
    // Show exactly what was understood before answering, and let the person correct it.
    qa = {
      transcript: heard.transcript,
      answer: '',
      audio: null,
      thinking: true
    };
    document.querySelector('#qa').innerHTML = answerBlock();
    const typed = document.querySelector('#askForm input');
    if (typed) typed.value = heard.transcript;
    await showAnswer(await post('/api/ask', {
      text: heard.transcript,
      language: heard.language_code
    }));
  } finally {
    button.textContent = '🎤 बोलिए · Ask by voice';
    if (qa?.thinking) {
      qa.thinking = false;
      qa.answer = 'जवाब नहीं मिल सका। फिर से कोशिश करें। · Could not get an answer. Please try again.';
      const area = document.querySelector('#qa');
      if (area) area.innerHTML = answerBlock();
    }
  }
}

function clarifyDialog(id) {
  const row = care.items.find(i => i.id === id),
    voice = care.voice_enabled;
  modal(`<h2 lang="hi">स्पष्टीकरण जोड़ें · Add the clarification</h2><div class="quote">${escapeHTML(row.evidence.raw_line)}</div>
    ${row.reasons.length?`<ul class="reasons">${row.reasons.map(r=>`<li>${escapeHTML(r)}</li>`).join('')}</ul>`:''}
    <p class="sub">Ask the doctor or pharmacist what this means, then say or type exactly what they told you.</p>
    <form id="clarifyForm" data-line="${id}">
    <button class="btn mic" type="button" data-act="noteMic" ${voice||BrowserSpeech?'':'disabled'}>🎤 बोलिए · Say it</button>
    ${voice||BrowserSpeech?'':'<p class="tiny muted">Voice needs Chrome or Edge, or a SARVAM_API_KEY. Type instead.</p>'}
    <label class="field">What they said (check and edit) · जो बताया गया
    <textarea name="text" required maxlength="500" lang="hi" placeholder="बोलकर या लिखकर">${escapeHTML(row.clarification||'')}</textarea></label>
    <button class="link tiny" type="button" data-act="noteListen">▶︎ सुनो · Listen to it back</button>
    <fieldset class="field"><legend>Who told you · किसने बताया</legend>
    ${[['doctor','डॉक्टर · Doctor'],['pharmacist','फार्मासिस्ट · Pharmacist'],['caregiver','देखभाल करने वाले · Caregiver']].map(([v,l],i)=>`<label class="check"><input type="radio" name="source" value="${v}" ${i?'':'checked'}>${l}</label>`).join('')}</fieldset>
    <label class="check"><input type="checkbox" name="confirmed" required>I listened to it and this is exactly what I was told.</label>
    <button class="btn" type="submit">Save clarification</button></form>`);
}

function noteDialog(questionId) {
  const q = assist.questions.find(x => x.id === questionId);
  modal(`<h2 lang="hi">डॉक्टर का जवाब जोड़ें</h2><div class="quote">${escapeHTML(q.text)}</div>
    <form id="noteForm" data-question="${q.id}"><label class="field">Medicine · कौन सी दवाई
    <select name="line_id" required>${assist.medicines.map(m=>`<option value="${m.id}" ${m.id===q.line_id?'selected':''}>${escapeHTML(m.title)}</option>`).join('')}</select></label>
    <button class="btn mic" type="button" data-act="noteMic">🎤 जवाब बोलिए · Say the answer</button>
    <label class="field">What was said (check and edit) · जो बताया गया
    <textarea name="text" required maxlength="500" lang="hi" placeholder="बोलकर या लिखकर"></textarea></label>
    <button class="link tiny" type="button" data-act="noteListen">▶︎ सुनो · Listen to it back</button>
    <fieldset class="field"><legend>Who told you · किसने बताया</legend>
    ${[['doctor','डॉक्टर · Doctor'],['pharmacist','फार्मासिस्ट · Pharmacist'],['caregiver','देखभाल करने वाले · Caregiver']].map(([v,l],i)=>`<label class="check"><input type="radio" name="source" value="${v}" ${i?'':'checked'}>${l}</label>`).join('')}</fieldset>
    <label class="check"><input type="checkbox" name="confirmed" required>I listened to it and this is exactly what I was told.</label>
    <button class="btn" type="submit">Save answer</button></form>`);
}
async function noteMic(button) {
  if (!care.voice_enabled && !assist.voice_enabled) return browserDictate(button);
  if (!rec) {
    await startRecording('note');
    if (rec) button.textContent = '■ रोकें · Stop';
    return;
  }
  button.textContent = 'सुन रहा हूँ… · Listening…';
  try {
    const result = await request('/api/notes/transcribe', {
      method: 'POST',
      body: await stopRecording()
    });
    const box = button.closest('form').elements.text;
    box.value = result.transcript;
    box.dispatchEvent(new Event('input', {
      bubbles: true
    }));
  } finally {
    button.textContent = '🎤 जवाब बोलिए · Say the answer';
  }
}

function uploadDialog() {
  if (!care.live_enabled) return modal('<h2>Upload a photo</h2><p class="sub">Gemini key not set. Photo upload needs GEMINI_API_KEY in the .env file. The demo prescription works without it.</p>');
  modal(`<h2>Upload a photo</h2><form id="uploadForm"><label class="field">De-identified prescription image<input name="file" type="file" required accept="image/jpeg,image/png,image/webp"></label><p class="tiny muted">JPG, PNG or WebP · Up to 5 MB</p><label class="check"><input name="consent" type="checkbox" required>I have permission to send this de-identified photo to Google Gemini for transcription.</label>${care.plan?'<p class="callout">A successful upload will replace this browser’s current plan and responses.</p>':''}<button class="btn">Read prescription</button></form>`);
}
async function viewSource(id) {
  const item = care.items.find(i => i.id === id),
    box = item?.evidence.box;
  modal('<h2>Prescription source</h2><p class="foot">' + (box ? 'Selected line' : 'Full image') + '</p><div id="sourceDetail"></div>');
  const detail = document.querySelector('#sourceDetail');
  const img = new Image();
  img.src = '/api/source?p=' + care.plan.id;
  await img.decode();
  if (box) {
    const c = document.createElement('canvas');
    c.className = 'dialog-img';
    c.setAttribute('aria-label', 'Prescription line crop');
    const x = img.width * box.xmin / 1000,
      y = img.height * box.ymin / 1000;
    c.width = Math.max(1, img.width * (box.xmax - box.xmin) / 1000);
    c.height = Math.max(1, img.height * (box.ymax - box.ymin) / 1000);
    c.getContext('2d').drawImage(img, x, y, c.width, c.height, 0, 0, c.width, c.height);
    detail.append(c);
    detail.insertAdjacentHTML('beforeend', '<button class="link" data-act="source">See full prescription</button>');
  } else {
    img.className = 'dialog-img';
    img.alt = 'Full prescription';
    detail.append(img);
  }
}
async function clickAction(button) {
  const act = button.dataset.act,
    id = button.dataset.id;
  if (act === 'welcome') return play('/static/welcome-hi.wav', button);
  if (act === 'mic') return micAsk(button);
  if (act === 'speechLang') {
    speechLang = button.dataset.lang;
    localStorage.speechLang = speechLang;
    return patientScreen();
  }
  if (act === 'demo' && care.plan) return modal('<h2>Load the demo prescription?</h2><p class="sub">This replaces the current plan and its notes for this browser.</p><div class="actions"><button class="btn" data-act="replaceDemo">Replace with the demo</button><button class="quiet" data-act="resume">Keep current plan</button></div>');
  if (act === 'demo' || act === 'replaceDemo') {
    await post('/api/demo', {
      previous_id: care.plan?.id ?? null
    });
    return navigate('review');
  }
  if (act === 'noteMic') return noteMic(button);
  if (act === 'replay' && qa?.audio) return playBase64(qa.audio, button);
  if (act === 'addNote') return noteDialog(id);
  if (act === 'clarify') return clarifyDialog(id);
  if (act === 'noteListen') {
    if (playing?.button === button) return stopVoice();
    const text = button.closest('form').elements.text.value.trim();
    if (!text) throw new Error('Say or type the answer first.');
    const res = await fetch('/api/notes/preview', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        text
      })
    });
    if (!res.ok) throw new Error((await res.json()).detail || 'Could not play this back.');
    return play(URL.createObjectURL(await res.blob()), button);
  }
  if (act === 'home' || act === 'patient') return navigate(act);
  if (act === 'resume') return navigate('review');
  if (act === 'reload') return load();
  if (act === 'upload') return uploadDialog();
  if (act === 'source' || act === 'crop') return viewSource(id);
  if (act === 'edit' && !window.confirm('Reopen this entry? Its audio and reminder will leave the patient view until you confirm again.')) return;
  if (act === 'edit' || act === 'hold') {
    const item = care.items.find(i => i.id === id);
    await post('/api/lines/' + id + '/' + act, {
      version: item.version
    });
    await load();
    return;
  }
  if (act === 'draftVoice') {
    if (playing?.button === button) {
      stopVoice();
      return;
    }
    const item = care.items.find(i => i.id === id);
    const spoken = button.closest('form').elements.spoken.value;
    const res = await fetch('/api/preview/' + id, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        version: item.version,
        spoken,
        language: button.closest('form').elements.language.value
      })
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(typeof err.detail === 'string' ? err.detail : 'Could not play this back. Try again.');
    }
    return play(URL.createObjectURL(await res.blob()), button);
  }
  const row = patient.items.find(i => i.id === id);
  if (act === 'listen') return play('/api/audio/' + id + '/' + row.version, button);
  if (act === 'preview') {
    stopVoice();
    preview.add(id);
    patientScreen();
    return;
  }
  if (act === 'taken' || act === 'snooze') {
    await post('/api/response/' + id, {
      version: row.version,
      action: act
    });
    await load();
    notify(act === 'taken' ? 'Response saved · ले ली' : 'Reminder snoozed for 10 minutes');
  }
}
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-act]');
  if (!b) return;
  b.disabled = true;
  try {
    await clickAction(b);
  } catch (err) {
    notify(err.message, true);
  } finally {
    b.disabled = false;
  }
});
document.addEventListener('input', e => {
  const form = e.target.closest('.approval');
  if (!form) return;
  if (e.target.name === 'spoken') stopVoice();
  if (e.target.name !== 'checked') form.elements.checked.checked = false;
  const row = care.items.find(item => item.id === form.dataset.id);
  reviewDrafts.set(row.id, {version: row.version, spoken: form.elements.spoken.value, language: form.elements.language.value,
    scheduled: form.elements.scheduled.value, checked: form.elements.checked.checked});
});
document.addEventListener('submit', async e => {
  const form = e.target;
  if (!form.matches('.approval,#uploadForm,#askForm,#noteForm,#clarifyForm')) return;
  e.preventDefault();
  const submitter = form.querySelector('[type=submit]') ?? form.querySelector('button.btn');
  submitter.disabled = true;
  try {
    const formData = new FormData(form);
    if (form.id === 'askForm') {
      await showAnswer(await post('/api/ask', {
        text: formData.get('text')
      }));
      return;
    }
    if (form.id === 'clarifyForm') {
      const row = care.items.find(i => i.id === form.dataset.line);
      await post('/api/lines/' + row.id + '/clarify', {
        version: row.version,
        text: formData.get('text'),
        source: formData.get('source'),
        confirmed: formData.has('confirmed')
      });
      dialog.close();
      await load();
      notify('Clarification saved. Now check the wording and confirm.');
      return;
    }
    if (form.id === 'noteForm') {
      await post('/api/notes', {
        line_id: formData.get('line_id'),
        text: formData.get('text'),
        source: formData.get('source'),
        confirmed: formData.has('confirmed'),
        question_id: form.dataset.question
      });
      dialog.close();
      await load();
      notify('Saved. It will be quoted when you ask again.');
      return;
    }
    if (form.id === 'uploadForm') {
      if (formData.get('file').size > 5 * 1024 * 1024) throw new Error('Choose an image under 5 MB.');
      if (care.plan) formData.set('previous_id', care.plan.id);
      formData.set('consent', 'true');
      submitter.textContent = 'Reading…';
      await request('/api/upload', {
        method: 'POST',
        body: formData
      });
      navigate('review');
    } else {
      const row = care.items.find(i => i.id === form.dataset.id);
      await post('/api/lines/' + row.id + '/approve', {
        version: row.version,
        spoken: formData.get('spoken'),
        language: formData.get('language'),
        checked: formData.has('checked'),
        scheduled: new Date(formData.get('scheduled')).toISOString()
      });
      await load();
      notify('Confirmed. The Hindi instruction is ready to play.');
    }
  } catch (err) {
    notify(err.message, true);
  } finally {
    submitter.disabled = false;
    if (form.id === 'uploadForm') submitter.textContent = 'Read prescription';
  }
});
document.querySelector('#navCare').onclick = () => navigate('review');
document.querySelector('#navPatient').onclick = () => navigate('patient');
window.addEventListener('hashchange', load);
window.addEventListener('pagehide', stopVoice);
dialog.addEventListener('close', () => {
  if (rec?.purpose === 'note') cancelRecording();
});
window.addEventListener('pagehide', cancelRecording);
setInterval(() => refreshPatient().catch(() => notify('Connection interrupted. Reconnecting…', true)), 4500);
document.addEventListener('visibilitychange', () => refreshPatient().catch(() => {}));
load();
