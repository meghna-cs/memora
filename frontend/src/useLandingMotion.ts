import { useEffect, useRef } from 'react';

const motionQuery = '(prefers-reduced-motion: no-preference)';
const pointerQuery = '(hover: hover) and (pointer: fine)';

export function useLandingMotion() {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const container = ref.current;
    if (!container) return;
    const root: HTMLDivElement = container;
    const motion = window.matchMedia(motionQuery);
    const finePointer = window.matchMedia(pointerQuery);
    const light = root.querySelector<HTMLElement>('.landing-light');
    let observer: IntersectionObserver | undefined;
    let frame = 0;
    let latest: PointerEvent | undefined;
    let activeCard: HTMLElement | undefined;
    let activeButton: HTMLElement | undefined;
    let x = 0;
    let y = 0;
    let started = false;

    const clearEffect = (element?: HTMLElement) => {
      element?.style.removeProperty('--pointer-x');
      element?.style.removeProperty('--pointer-y');
    };

    function settle() {
      cancelAnimationFrame(frame);
      frame = 0;
      latest = undefined;
      started = false;
      root.removeAttribute('data-pointer-active');
      clearEffect(root);
      clearEffect(activeCard);
      clearEffect(activeButton);
      activeCard = undefined;
      activeButton = undefined;
    }

    function update() {
      frame = 0;
      if (!latest || !light) return;
      const { clientX, clientY } = latest;
      const element = document.elementFromPoint(clientX, clientY);
      if (!element || !root.contains(element)) {
        settle();
        return;
      }
      const card = element?.closest<HTMLElement>('[data-tilt]');
      const button = element?.closest<HTMLElement>('[data-magnet]');
      if (!started) { x = clientX; y = clientY; started = true; }
      x += (clientX - x) * .16;
      y += (clientY - y) * .16;
      light.style.translate = x + 'px ' + y + 'px';
      root.dataset.pointerActive = '';
      root.style.setProperty('--pointer-x', String(2 * x / window.innerWidth - 1));
      root.style.setProperty('--pointer-y', String(2 * y / window.innerHeight - 1));
      if (activeCard !== card) { clearEffect(activeCard); activeCard = card ?? undefined; }
      if (activeButton !== button) { clearEffect(activeButton); activeButton = button ?? undefined; }
      for (const item of [activeCard, activeButton]) {
        if (!item) continue;
        const bounds = item.getBoundingClientRect();
        const unit = (pos: number, min: number, span: number) => Math.max(-1, Math.min(1, 2 * (pos - min) / span - 1));
        item.style.setProperty('--pointer-x', String(unit(x, bounds.left, bounds.width)));
        item.style.setProperty('--pointer-y', String(unit(y, bounds.top, bounds.height)));
      }
      if (Math.abs(clientX - x) + Math.abs(clientY - y) > .3) frame = requestAnimationFrame(update);
    }

    function move(event: PointerEvent) {
      if (!motion.matches || !finePointer.matches || event.pointerType !== 'mouse') return;
      latest = event;
      if (!frame) frame = requestAnimationFrame(update);
    }

    function scroll() {
      if (latest && !frame) frame = requestAnimationFrame(update);
    }

    function configure() {
      settle();
      observer?.disconnect();
      if (!motion.matches || !('IntersectionObserver' in window)) return;
      observer = new IntersectionObserver((entries) => {
        for (const { target, isIntersecting } of entries) {
          if (!isIntersecting) continue;
          target.setAttribute('data-entered', '');
          observer?.unobserve(target);
        }
      }, { rootMargin: '0px 0px -36px', threshold: 0 });
      root.querySelectorAll('[data-reveal]:not([data-entered])').forEach((element) => observer?.observe(element));
    }

    configure();
    root.addEventListener('pointermove', move, { passive: true });
    root.addEventListener('pointerleave', settle);
    window.addEventListener('scroll', scroll, { passive: true });
    motion.addEventListener('change', configure);
    finePointer.addEventListener('change', settle);
    return () => {
      settle();
      observer?.disconnect();
      root.removeEventListener('pointermove', move);
      root.removeEventListener('pointerleave', settle);
      window.removeEventListener('scroll', scroll);
      motion.removeEventListener('change', configure);
      finePointer.removeEventListener('change', settle);
    };
  }, []);
  return ref;
}
