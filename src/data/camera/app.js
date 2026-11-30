import {FaceLandmarker, FilesetResolver} from './vision_bundle.mjs';

const video = document.getElementById('video');
const status = document.getElementById('status');
const neutralButton = document.getElementById('neutral');
const list = document.getElementById('top');
const base = new URL('./', location.href);
let landmarker, busy = false, wantNeutral = false, lastVideoTime = -1, lastSent = 0, stopped = false;

function say(text, kind) { status.textContent = text; status.className = kind || ''; }

function showTop(top) {
  list.replaceChildren(...top.map(([name, value]) => {
    const li = document.createElement('li');
    const label = document.createElement('span'); label.textContent = name;
    const track = document.createElement('span'); track.className = 'track';
    const fill = document.createElement('span'); fill.className = 'fill'; fill.style.display = 'block';
    fill.style.width = Math.round(value * 100) + '%'; track.append(fill);
    const pct = document.createElement('span'); pct.textContent = Math.round(value * 100) + '%';
    li.append(label, track, pct); return li;
  }));
}

async function send(scores) {
  busy = true;
  const neutral = wantNeutral; wantNeutral = false;
  try {
    const response = await fetch(new URL('face', base), {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({scores, neutral})});
    if (!response.ok) throw new Error(response.status);
    const reply = await response.json();
    showTop(reply.top || []);
    say(scores ? (reply.neutral ? 'Connected to Blender' : 'Connected to Blender. Relax your face and press Set Neutral Face.')
               : 'No face found. Face the camera with good light.', scores ? 'ok' : 'bad');
    if (neutral) say('Neutral face set', 'ok');
  } catch (error) {
    stopped = true;
    say('Blender stopped the camera preview. You can close this window.', 'bad');
    video.srcObject?.getTracks().forEach(track => track.stop());
  } finally { busy = false; }
}

function loop() {
  if (stopped) return;
  if (landmarker && video.readyState >= 2 && video.currentTime !== lastVideoTime && !busy) {
    lastVideoTime = video.currentTime;
    const now = performance.now();
    const result = landmarker.detectForVideo(video, now);
    const shapes = result.faceBlendshapes && result.faceBlendshapes[0];
    if (shapes || now - lastSent > 500) {
      lastSent = now;
      const scores = shapes ? Object.fromEntries(shapes.categories.map(c => [c.categoryName, c.score])) : null;
      send(scores);
    }
  }
  if (video.requestVideoFrameCallback) video.requestVideoFrameCallback(loop); else requestAnimationFrame(loop);
}

neutralButton.addEventListener('click', () => { wantNeutral = true; });

async function main() {
  try {
    video.srcObject = await navigator.mediaDevices.getUserMedia({video: {facingMode: 'user', width: {ideal: 640}, height: {ideal: 480}}, audio: false});
    await video.play();
  } catch (error) {
    say('Camera blocked or not found. Allow camera access for this page in your browser (and on a Mac, in System Settings > Privacy & Security > Camera), then reload.', 'bad');
    return;
  }
  say('Loading face tracking…');
  const files = await FilesetResolver.forVisionTasks(new URL('wasm', base).href);
  const options = {baseOptions: {modelAssetPath: new URL('face_landmarker.task', base).href}, runningMode: 'VIDEO', numFaces: 1, outputFaceBlendshapes: true};
  try { landmarker = await FaceLandmarker.createFromOptions(files, {...options, baseOptions: {...options.baseOptions, delegate: 'GPU'}}); }
  catch (error) { landmarker = await FaceLandmarker.createFromOptions(files, {...options, baseOptions: {...options.baseOptions, delegate: 'CPU'}}); }
  neutralButton.disabled = false;
  say('Looking for your face…');
  loop();
}
main().catch(error => say('Face tracking failed to start: ' + error.message, 'bad'));
