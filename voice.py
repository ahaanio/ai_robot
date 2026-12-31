
import re
import sys
import time
import types
from collections import deque

import numpy as np
import sounddevice as sd
import torch
import whisper

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
MIC_RATE = 16000      # Whisper expects 16,000 sound samples per second
SPEECH_RATE = 24000   # Kokoro produces 24,000 sound samples per second

# Kokoro's British male voices. Try them all with voice_samples.py!
BRITISH_MALE_VOICES = ["bm_george", "bm_lewis", "bm_daniel", "bm_fable"]


class Ears:
    """Records from the microphone and turns speech into text with Whisper."""

    def __init__(self, model_name="base.en"):
        # Whisper sizes: tiny.en (fastest) < base.en < small.en < medium.en (most accurate)
        print(f"Loading Whisper '{model_name}' for speech recognition...")
        self.model = whisper.load_model(model_name, device=DEVICE)

    def listen(self):
        """Record until you press Enter, then return what you said as text."""
        chunks = []

        def save_chunk(indata, frames, time_info, status):
            chunks.append(indata.copy())   # called automatically for every bit of new audio

        with sd.InputStream(samplerate=MIC_RATE, channels=1, dtype="float32", callback=save_chunk):
            input("  Listening... speak, then press Enter when you're done.")

        if not chunks:
            return ""
        audio = np.concatenate(chunks)[:, 0]       # one long list of sound samples
        if len(audio) < MIC_RATE * 0.3:             # under 0.3 seconds: probably nothing said
            return ""

        return self.transcribe(audio)

    def transcribe(self, audio):
        """Turn a recording into text."""
        # Whisper is a Transformer too: it listens to the sound and predicts the words, token by token.
        # initial_prompt hints that "Jarvis" is a word it should expect, so it spells it correctly.
        result = self.model.transcribe(audio, language="en", fp16=(DEVICE == "cuda"),
                                       initial_prompt="Jarvis")
        return result["text"].strip()

    def calibrate(self, seconds=1.0):
        """Measure how loud the room is when nobody is talking, to set the 'speech' level."""
        print("  Measuring background noise... stay quiet for a second.")
        audio = sd.rec(int(MIC_RATE * seconds), samplerate=MIC_RATE, channels=1, dtype="float32")
        sd.wait()
        noise = float(np.sqrt(np.mean(audio ** 2)))
        # Speech must be clearly louder than the background (3x), with a sensible minimum
        self.threshold = max(0.015, noise * 3)
        print(f"  Background level {noise:.4f} -> speech level set to {self.threshold:.4f}")

    def wait_for_speech(self, start_timeout=None, silence_seconds=1.0, max_seconds=15):
        """Listen continuously. When someone starts talking, record until they go quiet,
        then return what they said as text. Returns "" if nothing useful was heard.

        start_timeout: give up if nobody starts talking within this many seconds (None = wait forever)
        """
        if not hasattr(self, "threshold"):
            self.calibrate()
        block_seconds = 0.03                                 
        block = int(MIC_RATE * block_seconds)
        before_speech = deque(maxlen=10)                    
        recording = []
        speaking = False
        quiet_blocks = 0
        quiet_needed = int(silence_seconds / block_seconds)
        started_waiting = time.time()

        with sd.InputStream(samplerate=MIC_RATE, channels=1, dtype="float32", blocksize=block) as mic:
            while True:
                data, _ = mic.read(block)
                chunk = data[:, 0].copy()
                loud = np.sqrt(np.mean(chunk ** 2)) > self.threshold  

                if not speaking:
                    before_speech.append(chunk)
                    if loud:                                   
                        speaking = True
                        recording = list(before_speech)
                    elif start_timeout and time.time() - started_waiting > start_timeout:
                        return ""
                else:
                    recording.append(chunk)
                    quiet_blocks = 0 if loud else quiet_blocks + 1
                    if quiet_blocks >= quiet_needed:           
                        break
                    if len(recording) * block_seconds > max_seconds:
                        break

        audio = np.concatenate(recording)
        if len(audio) < MIC_RATE * 0.5:
            return ""
        return self.transcribe(audio)


# Ways Whisper might write "Jarvis" when it mishears it slightly
WAKE_WORDS = ("jarvis", "jarvas", "javis", "jervis", "jarvus", "jarviss")


def split_wake_word(text):
    """If the text starts with the wake word, return (True, the rest of the sentence).

    "Jarvis, what time is it?"  ->  (True, "what time is it?")
    "Hey Jarvis."               ->  (True, "")
    "What's for dinner?"        ->  (False, "")
    """
    words = text.split()
    for i, word in enumerate(words[:3]):
        if word.lower().strip(",.!?;:'\"") in WAKE_WORDS:
            rest = " ".join(words[i + 1:]).lstrip(" ,.!?;:")
            return True, rest
    return False, ""



def ai_effect(audio, strength=0.5):
    """Make the voice sound like an AI system speaking through a building's speakers.

    Sound is just a long list of numbers (24,000 per second). We:
      1. add a few quiet, delayed copies of it -> a short echo, like a room with speakers
      2. take away some of the deep bass       -> a cleaner, slightly 'digital' tone
    strength: 0 = no effect, 0.5 = subtle, 1 = strong
    """
    if strength <= 0:
        return audio
    out = audio.copy()


    for delay_ms, loudness in [(23, 0.35), (41, 0.25), (67, 0.15), (97, 0.08)]:
        d = int(SPEECH_RATE * delay_ms / 1000)
        out[d:] += audio[:-d] * loudness * strength


    bass = np.convolve(out, np.ones(48) / 48, mode="same")
    out = out - 0.3 * strength * bass

    # Stop it getting too loud (which would crackle)
    peak = np.max(np.abs(out)) if len(out) else 0
    if peak > 0.99:
        out = out / peak * 0.99
    return out.astype(np.float32)


class Mouth:
    """Speaks text out loud with the Kokoro text-to-speech model."""

    def __init__(self, voice="bm_george", speed=1.0, effect=0.5):
        print(f"Loading Kokoro text-to-speech (voice: {voice})...")
        self.say_as = None   # only used by plan B
        try:
            import spacy   
            from kokoro import KPipeline
        
            self.pipeline = KPipeline(lang_code="b", repo_id="hexgrad/Kokoro-82M", device=DEVICE)
        except ImportError:
            
            print("  (spaCy isn't available, so using espeak for pronunciation instead.)")
            sys.modules["spacy"] = types.ModuleType("spacy")   # an empty stand-in, never used
            from kokoro import KPipeline
            from misaki.espeak import EspeakFallback
            # "e" skips the part that needs spaCy. The words still get British pronunciation.
            self.pipeline = KPipeline(lang_code="e", repo_id="hexgrad/Kokoro-82M", device=DEVICE)
            self.say_as = EspeakFallback(british=True)
        self.voice = voice
        self.speed = speed      
        self.effect = effect

    def _speech_parts(self, text):
        """Yields Kokoro's audio, one part at a time."""
        if self.say_as is None:
            yield from self.pipeline(text, voice=self.voice, speed=self.speed)
            return
        for sentence in re.split(r"(?<=[.!?;:])\s+|\n+", text):
        
            words = sentence.split()
            for i in range(0, len(words), 40):
                piece = types.SimpleNamespace(text=" ".join(words[i:i + 40]))
                sounds, _ = self.say_as(piece)
                if sounds:
                    yield from self.pipeline.generate_from_tokens(sounds[:510], voice=self.voice,
                                                                  speed=self.speed)

    def make_audio(self, text):
        """Turn text into a list of sound samples (without playing it)."""
        pieces = []
        
        for _, _, audio in self._speech_parts(text):
            if audio is not None:
                if isinstance(audio, torch.Tensor):
                    audio = audio.detach().cpu().numpy()
                pieces.append(np.asarray(audio, dtype=np.float32))
        if not pieces:
            return np.zeros(0, dtype=np.float32)
        return ai_effect(np.concatenate(pieces), self.effect)

    def speak(self, text):
        """Say the text out loud (waits until finished)."""
        if not text.strip():
            return
        audio = self.make_audio(text)
        if len(audio):
            sd.play(audio, SPEECH_RATE)
            sd.wait()
