"use client";

import { useState, useEffect } from "react";

export function useMissionClock(): string {
  const [clock, setClock] = useState<string>("");

  useEffect(() => {
    function updateClock() {
      const now = new Date();
      const year = now.getUTCFullYear();
      const month = String(now.getUTCMonth() + 1).padStart(2, "0");
      const day = String(now.getUTCDate()).padStart(2, "0");
      const hours = String(now.getUTCHours()).padStart(2, "0");
      const minutes = String(now.getUTCMinutes()).padStart(2, "0");
      const seconds = String(now.getUTCSeconds()).padStart(2, "0");
      setClock(`${year}.${month}.${day}::${hours}:${minutes}:${seconds}Z`);
    }

    updateClock();
    const interval = setInterval(updateClock, 1000);
    return () => clearInterval(interval);
  }, []);

  return clock;
}
