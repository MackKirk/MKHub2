import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMediaQuery } from '@/hooks/useMediaQuery';
import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';
import { useScrollProgress } from '@/hooks/useScrollProgress';

const BASE = import.meta.env.BASE_URL;
const VIDEO_SRC = `${BASE}assets/media/hero/MK-Metals-U-Channel.mp4`;
const STATIC_SRC = `${BASE}assets/media/hero/hero-static.jpg`;
const POSTER_SRC = `${BASE}assets/media/hero/hero-poster.jpg`;
const LOGO_WATERMARK = `${BASE}assets/brand/mkm-logo-globe.png`;

/** First 65% of scroll progress maps the full video; last 35% holds the final frame. */
const VIDEO_PROGRESS_END = 0.65;

function progressToVideoTime(progress: number, duration: number): number {
  if (!duration || !Number.isFinite(duration)) return 0;
  const t = Math.min(1, Math.max(0, progress)) / VIDEO_PROGRESS_END;
  const clamped = Math.min(1, Math.max(0, t));
  // Stay slightly before end to avoid some browsers looping/resetting
  return clamped * Math.max(0, duration - 0.05);
}

/** Fade the scroll hint out as the bend begins; reverse on scroll-up. */
const SCROLL_HINT_FADE_END = 0.08;

function heroCopyFrameClassName() {
  // Wide container alignment only — keep existing translate offsets for metal sheet composition
  return 'mk-container-wide -translate-x-6 md:-translate-x-12 lg:-translate-x-16';
}

/** Large, low-contrast mark behind the left copy column only. */
function HeroBrandWatermark() {
  return (
    <div
      className={`pointer-events-none absolute inset-x-0 top-0 z-[1] flex h-full items-start pt-[2%] ${heroCopyFrameClassName()}`}
      aria-hidden
    >
      <img
        src={LOGO_WATERMARK}
        alt=""
        className="w-[min(56rem,100%)] max-w-full -translate-x-48 translate-y-10 select-none object-contain object-left opacity-[0.045] md:w-[min(68rem,100%)] md:-translate-x-64 md:translate-y-14 lg:-translate-x-80 lg:translate-y-16"
      />
    </div>
  );
}

function HeroCopy() {
  return (
    <div
      className={`relative z-10 flex h-full flex-col justify-center py-10 md:py-12 md:pb-16 ${heroCopyFrameClassName()}`}
    >
      <p className="mk-hero-eyebrow mk-hero-enter mk-hero-enter-1">
        Architectural sheet metal fabrication
      </p>
      <h1 className="mk-hero-title mk-hero-enter mk-hero-enter-2 mt-4">
        Sheet metal formed for the work ahead
      </h1>
      <p className="mk-hero-desc mk-hero-enter mk-hero-enter-3 mt-5">
        Custom profiles from our Langley shop. Built to your dimensions, gauge, and colour.
      </p>
      <div className="mk-hero-enter mk-hero-enter-4 mt-7 flex flex-wrap gap-3">
        <Link to="/quote" className="mk-btn-primary">
          Request a Quote
        </Link>
        <Link to="/catalog" className="mk-btn-ghost">
          Explore Products
        </Link>
      </div>
    </div>
  );
}

function ScrollFoldHint({ progress }: { progress: number }) {
  const opacity = Math.max(0, 1 - progress / SCROLL_HINT_FADE_END);
  if (opacity <= 0.01) return null;

  return (
    <div
      className={`pointer-events-none absolute inset-x-0 bottom-6 z-10 md:bottom-8 ${heroCopyFrameClassName()}`}
      style={{ opacity, transition: 'opacity 120ms linear' }}
      aria-hidden
    >
      <div className="flex items-center gap-2.5 text-[11px] font-medium uppercase tracking-[0.18em] text-white/45">
        <span className="hidden h-px w-6 bg-white/30 sm:block" aria-hidden />
        <span>Scroll to see the fold</span>
        <svg
          width="11"
          height="14"
          viewBox="0 0 12 16"
          fill="none"
          xmlns="http://www.w3.org/2000/svg"
          className="mk-scroll-hint-arrow shrink-0 text-white/55"
        >
          <path
            d="M6 1v12.5M6 13.5L2.5 10M6 13.5L9.5 10"
            stroke="currentColor"
            strokeWidth="1.15"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </div>
    </div>
  );
}

function StaticHero() {
  return (
    <section
      className="relative min-h-[100svh] overflow-hidden bg-black"
    >
      <img
        src={STATIC_SRC}
        alt=""
        className="absolute inset-0 h-full w-full object-cover object-right"
        onError={(e) => {
          (e.currentTarget as HTMLImageElement).style.display = 'none';
        }}
      />
      <div className="absolute inset-0 bg-gradient-to-r from-black/75 via-black/45 to-transparent" />
      <div className="absolute inset-x-0 top-0 h-[100svh] pt-[var(--mk-header-h,3.5rem)]">
        <HeroBrandWatermark />
        <HeroCopy />
      </div>
    </section>
  );
}

function ScrubHero() {
  const trackRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  // Header is fixed/overlay on Home — pin the stage to the viewport top.
  const progress = useScrollProgress(trackRef, true, { stickyOffset: 0 });
  const [duration, setDuration] = useState(0);
  const [videoReady, setVideoReady] = useState(false);
  const [videoFailed, setVideoFailed] = useState(false);
  const pendingTime = useRef(0);
  const seeking = useRef(false);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || videoFailed) return;
    const target = progressToVideoTime(progress, duration || video.duration || 0);
    pendingTime.current = target;

    if (!videoReady || !Number.isFinite(video.duration) || video.duration === 0) return;

    const apply = () => {
      if (seeking.current) return;
      if (Math.abs(video.currentTime - pendingTime.current) < 0.04) return;
      seeking.current = true;
      try {
        video.currentTime = pendingTime.current;
      } catch {
        seeking.current = false;
      }
    };

    apply();
  }, [progress, duration, videoReady, videoFailed]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    const onSeeked = () => {
      seeking.current = false;
      if (Math.abs(video.currentTime - pendingTime.current) > 0.05) {
        try {
          video.currentTime = pendingTime.current;
          seeking.current = true;
        } catch {
          /* ignore */
        }
      }
    };

    const onLoaded = () => {
      setDuration(video.duration || 0);
      setVideoReady(true);
      video.pause();
      try {
        video.currentTime = progressToVideoTime(progress, video.duration || 0);
      } catch {
        /* ignore */
      }
    };

    const onError = () => setVideoFailed(true);

    video.addEventListener('seeked', onSeeked);
    video.addEventListener('loadedmetadata', onLoaded);
    video.addEventListener('error', onError);
    if (video.readyState >= 1) onLoaded();

    return () => {
      video.removeEventListener('seeked', onSeeked);
      video.removeEventListener('loadedmetadata', onLoaded);
      video.removeEventListener('error', onError);
    };
    // progress intentionally omitted — only rebind media events
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [videoFailed]);

  if (videoFailed) {
    return <StaticHero />;
  }

  return (
    <div ref={trackRef} className="relative h-[200vh]">
      <div
        className="sticky top-0 h-[100svh] overflow-hidden bg-black"
      >
        <video
          ref={videoRef}
          className="absolute inset-0 h-full w-full object-cover object-center"
          src={VIDEO_SRC}
          poster={POSTER_SRC}
          muted
          playsInline
          preload="auto"
          disablePictureInPicture
          controls={false}
          aria-hidden
        />
        {!videoReady && (
          <img
            src={POSTER_SRC}
            alt=""
            className="absolute inset-0 h-full w-full object-cover object-center"
          />
        )}
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-r from-black/55 via-black/25 to-transparent" />
        {/* Copy stays in the viewport band; leave room under the overlay header */}
        <div className="absolute inset-x-0 top-0 h-full pt-[var(--mk-header-h,3.5rem)]">
          <HeroBrandWatermark />
          <HeroCopy />
          <ScrollFoldHint progress={progress} />
        </div>
      </div>
    </div>
  );
}

export default function ScrollFabricationHero() {
  const reducedMotion = usePrefersReducedMotion();
  const isDesktop = useMediaQuery('(min-width: 768px)');

  const hero = !isDesktop || reducedMotion ? <StaticHero /> : <ScrubHero />;

  return (
    <div id="mk-home-hero" data-mk-home-hero>
      {hero}
    </div>
  );
}
