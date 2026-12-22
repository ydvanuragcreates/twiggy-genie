// Voice ordering with the browser's own speech services (Web Speech API): no server, no API key.
// Speech recognition exists in Chrome, Edge and Safari; read-aloud (speechSynthesis) almost everywhere.

/* eslint-disable @typescript-eslint/no-explicit-any */

export interface Recognizer {
  start: () => void;
  stop: () => void;
}

const SpeechRecognitionImpl = (): any =>
  typeof window === "undefined" ? undefined : (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;

export const canListen = () => Boolean(SpeechRecognitionImpl());
export const canSpeak = () => typeof window !== "undefined" && "speechSynthesis" in window;

/**
 * Listen for one utterance. onText gets the words so far (interim), onDone the final text
 * (empty if nothing was heard), onError a readable reason.
 */
export function createRecognizer(handlers: {
  onText: (text: string) => void;
  onDone: (text: string) => void;
  onError: (message: string) => void;
}): Recognizer | null {
  const Impl = SpeechRecognitionImpl();
  if (!Impl) return null;
  const rec = new Impl();
  rec.lang = "en-IN"; // Indian English; copes with Hinglish food names
  rec.interimResults = true;
  rec.continuous = false;
  let text = "";
  rec.onresult = (e: any) => {
    text = Array.from(e.results as ArrayLike<any>)
      .map((r: any) => r[0].transcript)
      .join("");
    handlers.onText(text);
  };
  rec.onerror = (e: any) => {
    const reason: Record<string, string> = {
      "not-allowed": "Microphone access was blocked. Allow it in the browser to order by voice.",
      "no-speech": "I didn't hear anything. Try again?",
      "audio-capture": "No microphone was found.",
      network: "Speech recognition needs an internet connection.",
    };
    if (e.error !== "aborted") handlers.onError(reason[e.error] ?? "Voice input stopped.");
  };
  rec.onend = () => handlers.onDone(text.trim());
  return { start: () => rec.start(), stop: () => rec.stop() };
}

/** Genie's reply as plain speech: no Markdown symbols, "₹272" read as "272 rupees". */
export function speechText(text: string): string {
  return text
    .replace(/\*\*/g, "")
    .replace(/^\s*(?:[-*•]|\d+[.)])\s+/gm, "")
    .replace(/₹\s?(\d[\d,]*)/g, "$1 rupees")
    .replace(/\s+/g, " ")
    .trim();
}

/** Read Genie's reply aloud. */
export function speak(text: string) {
  if (!canSpeak()) return;
  const plain = speechText(text);
  if (!plain) return;
  window.speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(plain);
  u.lang = "en-IN";
  const voice = window.speechSynthesis.getVoices().find((v) => v.lang === "en-IN");
  if (voice) u.voice = voice;
  window.speechSynthesis.speak(u);
}

export function stopSpeaking() {
  if (canSpeak()) window.speechSynthesis.cancel();
}
