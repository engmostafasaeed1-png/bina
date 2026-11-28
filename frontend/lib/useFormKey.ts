"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * A key for a filter form whose fields start from the address's filters (`text`, their
 * serialised form). The key changes, so the form is drawn again from the address, only when the
 * address moves on its own (Back, Forward, a link). It does not change when the form itself
 * applied or cleared the filters: call `markApplied` with the text that will result first, and
 * the form, its fields and its focus stay as they are.
 */
export function useFormKey(text: string): { key: number; markApplied: (next: string) => void } {
  const [key, setKey] = useState(0);
  const applied = useRef<string | null>(null);
  const last = useRef(text);

  useEffect(() => {
    if (text === last.current) return;
    last.current = text;
    if (text !== applied.current) setKey((k) => k + 1);
    applied.current = null;
  }, [text]);

  const markApplied = useCallback((next: string) => {
    applied.current = next;
  }, []);

  return { key, markApplied };
}
