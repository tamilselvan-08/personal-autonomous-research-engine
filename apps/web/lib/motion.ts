"use client";

import { gsap } from "gsap";
import { useEffect, useLayoutEffect, type DependencyList, type RefObject } from "react";

/**
 * Restrained motion with GSAP. Every animation runs inside `gsap.context()` scoped to one
 * element and is reverted on unmount, so nothing leaks between pages.
 *
 * Motion is skipped entirely when the user prefers reduced motion, during server rendering,
 * and under Vitest, so tests stay instant. Only `gsap.from` tweens on opacity and
 * transform are used: content is fully visible without JavaScript and never starts hidden
 * in CSS.
 */

const useIsoLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

export const EASE = "power2.out";

export function motionAllowed(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  if (process.env.NODE_ENV === "test") return false;
  return !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function useGsap(
  scope: RefObject<HTMLElement | null>,
  build: (ctx: { gsap: typeof gsap; root: HTMLElement }) => void,
  deps: DependencyList = [],
): void {
  useIsoLayoutEffect(() => {
    const root = scope.current;
    if (!root || !motionAllowed()) return;
    const ctx = gsap.context(() => build({ gsap, root }), root);
    return () => ctx.revert();
  }, deps);
}

/** Elements matching `selector` (default: those marked `data-animate`) rise and fade in,
 * one after another. */
export function useStaggerIn(
  scope: RefObject<HTMLElement | null>,
  deps: DependencyList = [],
  selector = "[data-animate]",
): void {
  useGsap(
    scope,
    ({ gsap, root }) => {
      const items = root.querySelectorAll(selector);
      if (!items.length) return;
      gsap.from(items, { opacity: 0, y: 10, duration: 0.4, ease: EASE, stagger: 0.06 });
    },
    deps,
  );
}

/** One element slides in gently (a panel or an opened accordion). */
export function useEnter(
  scope: RefObject<HTMLElement | null>,
  deps: DependencyList = [],
  from: gsap.TweenVars = { opacity: 0, y: 8 },
): void {
  useGsap(
    scope,
    ({ gsap, root }) => {
      gsap.from(root, { duration: 0.35, ease: EASE, ...from });
    },
    deps,
  );
}
