"use client";

import { useEffect, useState } from "react";

/** Honest waiting state: the local model can be slow, so show elapsed time. */
export function ThinkingIndicator() {
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(
      () => setSeconds(Math.floor((Date.now() - started) / 1000)),
      1000,
    );
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div className="chat-typing">
      <span className="typing-bars" aria-hidden="true">
        <i /><i /><i /><i />
      </span>
      <span role="status">SmartCampus AI prépare une réponse…</span>
      {seconds >= 3 ? <span className="typing-time" aria-hidden="true">{seconds} s</span> : null}
    </div>
  );
}
