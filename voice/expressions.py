"""Facial-expression state machine (Master Plan 2, Phase 13, re-audit item 8).

The avatar's face is driven by a small, deterministic state machine:
an emotion selects a target set of facial parameters (brow, eyes,
mouth, head) and the machine interpolates towards it in fixed steps,
so the face moves smoothly instead of snapping between expressions.

The emotion for a reply comes from the message itself — a keyword
sentiment scorer for Urdu + English — or from the persona's mood
(UNIQUE is serious/calm by default, UNICA warm). Nothing here reads
audio or video; it is a presentation layer over text the brain
already produced.

Parameter ranges: every field is 0.0–1.0 except ``head_tilt``,
which is -1.0 (left) to 1.0 (right).
"""

from __future__ import annotations

from dataclasses import dataclass

# Interpolation per step: 0.2 moves 20% of the remaining distance to
# the target each step, so a transition settles in ~10 steps without
# ever overshooting. Deterministic — no randomness anywhere.
STEP_FRACTION = 0.2


@dataclass(frozen=True)
class ExpressionParams:
    """One facial pose. All fields 0.0–1.0 except head_tilt (-1..1)."""

    brow_raise: float = 0.0  # eyebrows lifted (surprise, warmth)
    brow_furrow: float = 0.0  # eyebrows drawn together (anger, concern)
    eye_open: float = 0.5  # how wide the eyes are
    smile: float = 0.0  # mouth corners lifted
    mouth_open: float = 0.0  # jaw dropped (speaking, surprise)
    head_tilt: float = 0.0  # -1 left .. 1 right (listening, thinking)
    head_nod: float = 0.0  # small affirmative nod amount

    def clamped(self) -> "ExpressionParams":
        """Same pose with every field inside its legal range."""
        return ExpressionParams(
            brow_raise=min(1.0, max(0.0, self.brow_raise)),
            brow_furrow=min(1.0, max(0.0, self.brow_furrow)),
            eye_open=min(1.0, max(0.0, self.eye_open)),
            smile=min(1.0, max(0.0, self.smile)),
            mouth_open=min(1.0, max(0.0, self.mouth_open)),
            head_tilt=min(1.0, max(-1.0, self.head_tilt)),
            head_nod=min(1.0, max(0.0, self.head_nod)),
        )

    def lerp(self, other: "ExpressionParams", t: float) -> "ExpressionParams":
        """Linear interpolation towards ``other`` by fraction ``t``."""
        t = min(1.0, max(0.0, t))
        return ExpressionParams(
            brow_raise=self.brow_raise + (other.brow_raise - self.brow_raise) * t,
            brow_furrow=self.brow_furrow + (other.brow_furrow - self.brow_furrow) * t,
            eye_open=self.eye_open + (other.eye_open - self.eye_open) * t,
            smile=self.smile + (other.smile - self.smile) * t,
            mouth_open=self.mouth_open + (other.mouth_open - self.mouth_open) * t,
            head_tilt=self.head_tilt + (other.head_tilt - self.head_tilt) * t,
            head_nod=self.head_nod + (other.head_nod - self.head_nod) * t,
        ).clamped()

    def distance_to(self, other: "ExpressionParams") -> float:
        """Largest single-field gap — the transition is done when ~0."""
        return max(
            abs(self.brow_raise - other.brow_raise),
            abs(self.brow_furrow - other.brow_furrow),
            abs(self.eye_open - other.eye_open),
            abs(self.smile - other.smile),
            abs(self.mouth_open - other.mouth_open),
            abs(self.head_tilt - other.head_tilt),
            abs(self.head_nod - other.head_nod),
        )

    def to_dict(self) -> dict:
        return {
            "brow_raise": round(self.brow_raise, 3),
            "brow_furrow": round(self.brow_furrow, 3),
            "eye_open": round(self.eye_open, 3),
            "smile": round(self.smile, 3),
            "mouth_open": round(self.mouth_open, 3),
            "head_tilt": round(self.head_tilt, 3),
            "head_nod": round(self.head_nod, 3),
        }


# Emotion -> target pose. "speaking" and "listening" are activity
# states, not feelings: speaking opens the mouth (the viseme timeline
# then shapes it frame by frame), listening tilts the head.
EMOTIONS: dict[str, ExpressionParams] = {
    "neutral": ExpressionParams(brow_raise=0.1, eye_open=0.5, mouth_open=0.05),
    "happy": ExpressionParams(
        brow_raise=0.4, eye_open=0.6, smile=0.9, mouth_open=0.25, head_nod=0.3
    ),
    "warm": ExpressionParams(
        brow_raise=0.3, eye_open=0.55, smile=0.7, mouth_open=0.15, head_tilt=0.2
    ),
    "sad": ExpressionParams(
        brow_raise=0.5, brow_furrow=0.2, eye_open=0.35, smile=0.0,
        mouth_open=0.05, head_tilt=-0.3,
    ),
    "angry": ExpressionParams(
        brow_raise=0.0, brow_furrow=0.9, eye_open=0.6, smile=0.0,
        mouth_open=0.15,
    ),
    "surprised": ExpressionParams(
        brow_raise=0.9, eye_open=1.0, smile=0.1, mouth_open=0.7
    ),
    "thinking": ExpressionParams(
        brow_raise=0.2, brow_furrow=0.3, eye_open=0.45, mouth_open=0.0,
        head_tilt=0.5,
    ),
    "listening": ExpressionParams(
        brow_raise=0.2, eye_open=0.6, mouth_open=0.0, head_tilt=0.35,
        head_nod=0.2,
    ),
    "speaking": ExpressionParams(
        brow_raise=0.15, eye_open=0.55, smile=0.2, mouth_open=0.4
    ),
    "concerned": ExpressionParams(
        brow_raise=0.6, brow_furrow=0.4, eye_open=0.55, mouth_open=0.1,
        head_tilt=-0.2,
    ),
}

# Default resting emotion per persona (user's persona order: UNICA
# speaks first and is warm; UNIQUE is serious/calm).
PERSONA_DEFAULT_EMOTION = {"unica": "warm", "unique": "neutral"}

# Mood words the user (or the brain) can set -> emotion. Unknown
# words fall back to "neutral" instead of raising.
MOOD_TO_EMOTION = {
    "serious": "neutral",
    "calm": "neutral",
    "neutral": "neutral",
    "happy": "happy",
    "warm": "warm",
    "loving": "warm",
    "sad": "sad",
    "angry": "angry",
    "surprised": "surprised",
    "thinking": "thinking",
    "listening": "listening",
    "speaking": "speaking",
    "concerned": "concerned",
}

# Keyword sentiment: (emotion, [Urdu words], [English words]).
# Scored per whole word / substring match on the lowered text; the
# emotion with the most hits wins, ties keep the earlier-listed one.
_SENTIMENT_KEYWORDS: list[tuple[str, list[str], list[str]]] = [
    (
        "happy",
        ["خوش", "مبارک", "شاباش", "بہت اچھا", "مزہ", "ہنسی", "پیار"],
        ["happy", "great", "wonderful", "excellent", "amazing", "love",
         "congratulations", "awesome", "brilliant"],
    ),
    (
        "sad",
        ["افسوس", "دکھ", "غم", "اداس", "رونا", "پریشان"],
        ["sad", "sorry", "unfortunately", "miss you", "cry", "grief"],
    ),
    (
        "angry",
        ["غصہ", "ناراض", "غضب"],
        ["angry", "furious", "outrageous", "unacceptable"],
    ),
    (
        "surprised",
        ["واہ", "حیران", "کیا بات"],
        ["wow", "surprised", "incredible", "unbelievable", "really?"],
    ),
    (
        "concerned",
        ["خیال", "فکر", "احتیاط", "خطرہ"],
        ["careful", "worried", "concern", "danger", "warning"],
    ),
    (
        "thinking",
        ["سوچ", "غور"],
        ["think", "consider", "maybe", "perhaps", "hmm"],
    ),
]


def sentiment_of(text: str) -> str:
    """Best-guess emotion for ``text`` from keywords; ``"neutral"`` default.

    Empty text is neutral. Keyword hits are counted, not just
    presence — a message with two happy words and one sad word reads
    happy.
    """
    lowered = (text or "").lower()
    if not lowered.strip():
        return "neutral"
    best_emotion = "neutral"
    best_hits = 0
    for emotion, urdu_words, english_words in _SENTIMENT_KEYWORDS:
        hits = sum(1 for word in urdu_words if word in lowered)
        hits += sum(1 for word in english_words if word in lowered)
        if hits > best_hits:
            best_hits = hits
            best_emotion = emotion
    return best_emotion


def emotion_for_message(text: str, persona: str | None = None) -> str:
    """Emotion for a reply: message sentiment, else the persona default."""
    sentiment = sentiment_of(text)
    if sentiment != "neutral":
        return sentiment
    if persona:
        return PERSONA_DEFAULT_EMOTION.get(persona.strip().lower(), "neutral")
    return "neutral"


def emotion_for_mood(mood: str) -> str:
    """Map a mood word to an emotion; unknown moods are neutral."""
    return MOOD_TO_EMOTION.get((mood or "").strip().lower(), "neutral")


class ExpressionMachine:
    """Facial-expression state machine.

    Holds the current pose and a target emotion; each :meth:`step`
    moves the pose a fixed fraction towards the target, so callers
    (a timer, or the frontend's animation frame) get smooth motion
    for free. Pure and deterministic — no I/O, no randomness.
    """

    def __init__(self, emotion: str = "neutral"):
        self.emotion = self._checked(emotion)
        self.current: ExpressionParams = EMOTIONS[self.emotion]
        self.target: ExpressionParams = EMOTIONS[self.emotion]

    @staticmethod
    def _checked(emotion: str) -> str:
        if emotion not in EMOTIONS:
            raise ValueError(
                f"Unknown emotion {emotion!r}; known: {sorted(EMOTIONS)}."
            )
        return emotion

    def set_emotion(self, emotion: str) -> None:
        """New target emotion (pose moves towards it on :meth:`step`)."""
        self.emotion = self._checked(emotion)
        self.target = EMOTIONS[self.emotion]

    def set_mood(self, mood: str) -> None:
        """Target emotion from a mood word (unknown moods -> neutral)."""
        self.set_emotion(emotion_for_mood(mood))

    def react_to_message(self, text: str, persona: str | None = None) -> str:
        """Target emotion from a message's sentiment; returns it."""
        emotion = emotion_for_message(text, persona)
        self.set_emotion(emotion)
        return emotion

    def step(self, fraction: float = STEP_FRACTION) -> ExpressionParams:
        """Move one step towards the target; returns the new pose."""
        self.current = self.current.lerp(self.target, fraction)
        return self.current

    def settle(self, max_steps: int = 100) -> ExpressionParams:
        """Step until the pose is within 0.01 of the target (or cap)."""
        for _ in range(max_steps):
            if self.current.distance_to(self.target) < 0.01:
                break
            self.step()
        return self.current

    def snapshot(self) -> dict:
        """Current pose + emotion, JSON-serialisable."""
        return {"emotion": self.emotion, **self.current.to_dict()}
