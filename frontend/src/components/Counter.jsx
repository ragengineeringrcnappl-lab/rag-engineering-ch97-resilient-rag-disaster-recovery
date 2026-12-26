import React, { useEffect, useState } from "react";

// Animated count-up for stat cards. Eases out cubically over `duration` milliseconds.
export default function Counter({ value, duration = 700, suffix = "" }) {
  const [shown, setShown] = useState(0);
  useEffect(() => {
    const target = Number(value) || 0;
    const start = performance.now();
    let frame;
    const tick = (now) => {
      const t = Math.min(1, (now - start) / duration);
      setShown(Math.round(target * (1 - Math.pow(1 - t, 3))));
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value, duration]);
  return <span>{shown}{suffix}</span>;
}
