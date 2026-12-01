/* Lip-sync + facial-expression player (Master Plan 2, Phase 13).
 *
 * STANDALONE AND UNWIRED — nothing in frontend/app.js imports or
 * calls this file yet. Wiring is a coordinator decision; see
 * documentation/lipsync.md for the exact snippet.
 *
 * It consumes the metadata `VoiceService.synthesize_with_lipsync`
 * returns (`visemes`, `duration_s`, `expression`) and drives a
 * minimal avatar face:
 *   - `playVisemes(timeline)` moves the mouth through the viseme
 *     shapes on the audio clock (requestAnimationFrame).
 *   - `setExpression(params)` applies a facial pose (brow / eyes /
 *     mouth / head) with a CSS transition, so the face moves smoothly
 *     instead of snapping.
 *
 * The face is a plain inline SVG built by `buildFace(container)` —
 * no assets, no dependencies. Viseme shapes are mouth width/height
 * pairs; the mapping mirrors `voice/lipsync.py` (same viseme names).
 * `sil` = mouth closed.
 *
 * Usage (after wiring):
 *   const player = new LipSyncPlayer(document.getElementById('avatar'));
 *   const reply = await fetchSynthesizeWithLipsync(text); // coordinator endpoint
 *   player.setExpression(reply.expression);
 *   player.playVisemes(reply.visemes);
 *   playAudio(reply.audio, reply.media_type); // audio clock starts here
 */

'use strict';

// Viseme -> [mouthWidth (0..1), mouthHeight (0..1)].
const VISEME_MOUTH = {
  sil: [0.30, 0.02],
  PP: [0.25, 0.01], // lips closed
  FF: [0.35, 0.10], // lower lip to teeth
  TH: [0.35, 0.14],
  DD: [0.40, 0.12],
  SS: [0.38, 0.08],
  CH: [0.42, 0.22],
  KK: [0.38, 0.16],
  NN: [0.40, 0.12],
  RR: [0.42, 0.18],
  AA: [0.50, 0.55], // wide open
  E: [0.55, 0.20],
  I: [0.60, 0.12],
  O: [0.38, 0.38],
  U: [0.28, 0.30], // tight rounded
};

class LipSyncPlayer {
  constructor(container) {
    if (!container) throw new Error('LipSyncPlayer needs a container element.');
    this.container = container;
    this.face = buildFace(container);
    this.timeline = [];
    this.startedAt = 0;
    this.rafId = 0;
    this.playing = false;
    this.currentViseme = 'sil';
  }

  // Build/replace the face SVG inside the container. Returns the
  // element handles the player updates every frame.
  setExpression(params) {
    if (!params || typeof params !== 'object') return;
    const f = this.face;
    const clamp01 = (v) => Math.min(1, Math.max(0, Number(v) || 0));
    const browRaise = clamp01(params.brow_raise) * 6; // px lift
    const furrow = clamp01(params.brow_furrow) * 5; // px inward tilt
    const eyeOpen = 0.35 + clamp01(params.eye_open) * 0.65;
    const smile = clamp01(params.smile);
    const tilt = Math.min(1, Math.max(-1, Number(params.head_tilt) || 0)) * 6; // deg
    f.browL.setAttribute('transform', `translate(0 ${-browRaise}) rotate(${-furrow} 30 38)`);
    f.browR.setAttribute('transform', `translate(0 ${-browRaise}) rotate(${furrow} 70 38)`);
    f.eyeL.setAttribute('ry', (5 * eyeOpen).toFixed(2));
    f.eyeR.setAttribute('ry', (5 * eyeOpen).toFixed(2));
    f.mouthSmile = smile;
    f.head.setAttribute('transform', `rotate(${tilt.toFixed(2)} 50 50)`);
    this._applyMouth(this.currentViseme);
  }

  playVisemes(timeline) {
    this.stop();
    this.timeline = Array.isArray(timeline) ? timeline : [];
    if (this.timeline.length === 0) {
      this._applyMouth('sil');
      return;
    }
    this.playing = true;
    this.startedAt = performance.now();
    const tick = () => {
      if (!this.playing) return;
      const elapsed = (performance.now() - this.startedAt) / 1000;
      const frame = this._frameAt(elapsed);
      if (frame) {
        this._applyMouth(frame.viseme);
      } else if (elapsed > this.timeline[this.timeline.length - 1].end_s) {
        this._applyMouth('sil');
        this.playing = false;
        return;
      }
      this.rafId = requestAnimationFrame(tick);
    };
    this.rafId = requestAnimationFrame(tick);
  }

  stop() {
    this.playing = false;
    if (this.rafId) cancelAnimationFrame(this.rafId);
    this.rafId = 0;
    this._applyMouth('sil');
  }

  _frameAt(elapsedS) {
    for (const frame of this.timeline) {
      if (elapsedS >= frame.start_s && elapsedS < frame.end_s) return frame;
    }
    return null;
  }

  _applyMouth(viseme) {
    this.currentViseme = viseme;
    const shape = VISEME_MOUTH[viseme] || VISEME_MOUTH.sil;
    const smile = this.face.mouthSmile || 0;
    const w = (shape[0] * 28).toFixed(1); // rx in px (face is 100x100)
    const h = Math.max(0.5, shape[1] * 22 + smile * 2).toFixed(1);
    this.face.mouth.setAttribute('rx', w);
    this.face.mouth.setAttribute('ry', h);
  }
}

function buildFace(container) {
  container.innerHTML = [
    '<svg viewBox="0 0 100 100" width="100%" height="100%" role="img" aria-label="Assistant avatar">',
    '<g class="lipsync-head">',
    '<circle cx="50" cy="50" r="46" fill="#f2c9a0" stroke="#d9a06f" stroke-width="1"/>',
    '<line class="lipsync-brow-l" x1="22" y1="38" x2="38" y2="38" stroke="#5a3a1e" stroke-width="2.5" stroke-linecap="round"/>',
    '<line class="lipsync-brow-r" x1="62" y1="38" x2="78" y2="38" stroke="#5a3a1e" stroke-width="2.5" stroke-linecap="round"/>',
    '<ellipse class="lipsync-eye-l" cx="30" cy="48" rx="4" ry="5" fill="#222"/>',
    '<ellipse class="lipsync-eye-r" cx="70" cy="48" rx="4" ry="5" fill="#222"/>',
    '<ellipse class="lipsync-mouth" cx="50" cy="72" rx="8" ry="1" fill="#7a2e2e"/>',
    '</g></svg>',
  ].join('');
  const svg = container.querySelector('svg');
  return {
    head: svg.querySelector('.lipsync-head'),
    browL: svg.querySelector('.lipsync-brow-l'),
    browR: svg.querySelector('.lipsync-brow-r'),
    eyeL: svg.querySelector('.lipsync-eye-l'),
    eyeR: svg.querySelector('.lipsync-eye-r'),
    mouth: svg.querySelector('.lipsync-mouth'),
    mouthSmile: 0,
  };
}

// Export for the wiring step (plain script tag today, module later).
if (typeof module !== 'undefined' && module.exports) {
  module.exports = { LipSyncPlayer, VISEME_MOUTH };
}
