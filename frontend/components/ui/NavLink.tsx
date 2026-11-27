"use client";

import { startTransition, type ComponentProps } from "react";

import { Link, useRouter } from "@/i18n/navigation";
import { routing } from "@/i18n/routing";

/** The longest a screen change waits for the new screen: a slow route never holds it longer. */
export const TRANSITION_SAFETY_MS = 400;

type LinkProps = ComponentProps<typeof Link>;
type Href = Parameters<ReturnType<typeof useRouter>["push"]>[0];
type Pusher = { push: (href: Href) => void };

type TransitionDocument = Document & {
  startViewTransition?: (update: () => Promise<void>) => { finished: Promise<unknown> };
};

/** The update of the transition in progress, if any: called when the new screen has rendered. */
let finishUpdate: (() => void) | null = null;

/**
 * Called by the portal's `NavigationWatcher` when the address has changed and the new screen
 * has rendered: the transition in progress, if any, may take its picture of it.
 */
export function navigationRendered(): void {
  finishUpdate?.();
}

function prefersReducedMotion(): boolean {
  return (
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

function canTransition(): boolean {
  const doc = document as TransitionDocument;
  return typeof doc.startViewTransition === "function" && !prefersReducedMotion();
}

/**
 * Goes to `href` inside a view transition (the old screen cross-fades into the new one), or just
 * pushes when the browser has none or the user prefers reduced motion. The transition's update
 * ends when the address has changed and the new screen has rendered, or after
 * `TRANSITION_SAFETY_MS`. Resolves when the transition has finished.
 */
export function navigateWithTransition(router: Pusher, href: Href): Promise<void> {
  if (!canTransition() || (typeof href === "string" && isCurrentPage(href))) {
    router.push(href);
    return Promise.resolve();
  }
  const doc = document as TransitionDocument;
  const transition = doc.startViewTransition!(
    () =>
      new Promise<void>((resolve) => {
        finishUpdate?.(); // a change still waiting is over: this one replaces it
        const done = () => {
          clearTimeout(timer);
          if (finishUpdate === done) finishUpdate = null;
          resolve();
        };
        const timer = setTimeout(done, TRANSITION_SAFETY_MS);
        finishUpdate = done;
        startTransition(() => router.push(href));
      }),
  );
  return transition.finished.then(
    () => undefined,
    () => undefined, // a skipped transition has still navigated
  );
}

/** Whether `href` (an address without the locale) is the page the browser is on. */
function isCurrentPage(href: string): boolean {
  const url = new URL(href, window.location.href);
  const prefix = routing.locales.find(
    (l) => window.location.pathname.startsWith(`/${l}/`) || window.location.pathname === `/${l}`,
  );
  const here = prefix
    ? window.location.pathname.slice(prefix.length + 1) || "/"
    : window.location.pathname;
  return url.pathname === here && url.search === window.location.search;
}

function sameOrigin(href: string): boolean {
  try {
    return new URL(href, window.location.href).origin === window.location.origin;
  } catch {
    return false;
  }
}

/**
 * Takes `name` for one transition: any other element that holds it now gives it up (two
 * elements with one name cancel the transition) and gets it back with `release`.
 */
function claimName(link: HTMLElement, name: string): () => void {
  const given: [HTMLElement, string][] = [];
  for (const el of document.querySelectorAll<HTMLElement>("[style*='view-transition-name']")) {
    if (el !== link && el.style.getPropertyValue("view-transition-name") === name) {
      given.push([el, name]);
      el.style.setProperty("view-transition-name", "none");
    }
  }
  link.style.setProperty("view-transition-name", name);
  link.style.viewTransitionName = name;
  return () => {
    link.style.removeProperty("view-transition-name");
    link.style.viewTransitionName = "";
    for (const [el, value] of given) el.style.setProperty("view-transition-name", value);
  };
}

export type NavLinkProps = LinkProps & {
  /** The `view-transition-name` this link takes for its own click (the title it leads to). */
  transitionName?: string;
};

/**
 * `Link`, with a view transition on a plain left click when the browser can and the user has not
 * asked for reduced motion; otherwise exactly `Link`. Modified clicks, other targets, downloads
 * and other origins are left to the browser.
 */
export function NavLink({ transitionName, onClick, target, download, ...props }: NavLinkProps) {
  const router = useRouter();

  return (
    <Link
      {...props}
      target={target}
      download={download}
      onClick={(event) => {
        onClick?.(event);
        if (event.defaultPrevented) return;
        const plain =
          event.button === 0 && !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey);
        const own = (target === undefined || target === "_self") && !download;
        const href = props.href;
        // A route object is left to the Link.
        // Options the transition path would drop: the Link keeps them.
        const plainLink = !props.replace && props.scroll !== false && props.locale === undefined;
        if (typeof href !== "string" || !plain || !own || !plainLink || !sameOrigin(href)) return;
        if (isCurrentPage(href) || !canTransition()) return;
        event.preventDefault();
        const release = transitionName ? claimName(event.currentTarget, transitionName) : null;
        void navigateWithTransition(router, href).finally(() => release?.());
      }}
    />
  );
}
