import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import PageHeader from '@/components/PageHeader';
import { useInView } from '@/hooks/useInView';

const CAP_BASE = `${import.meta.env.BASE_URL}assets/media/capabilities`;

type Capability = {
  n: string;
  title: string;
  description: string;
  imageSrc: string;
  imagePosition: string;
  imageAlt: string;
  /** Desktop: image on the left (Forming). Mobile always stacks image above text. */
  imageFirst: boolean;
};

const CAPABILITIES: Capability[] = [
  {
    n: '01',
    title: 'Shearing',
    description:
      'Flat sheet cut to length for architectural profiles, panels, and trim runs.',
    imageSrc: `${CAP_BASE}/shearing.jpg`,
    imagePosition: 'center',
    imageAlt: 'Metal shearing machine cutting flat sheet in the shop',
    imageFirst: false,
  },
  {
    n: '02',
    title: 'Forming',
    description:
      'Brake and roll forming for flashings, panels, corners, and custom bends to your dimensions.',
    imageSrc: `${CAP_BASE}/forming.jpg`,
    imagePosition: '68% center',
    imageAlt: 'Press brake forming an aluminum profile',
    imageFirst: true,
  },
  {
    n: '03',
    title: 'Custom fabrication',
    description:
      'Send a sketch, photo, PDF, or CAD file with gauge and colour — we form to the job and quote into production.',
    imageSrc: `${CAP_BASE}/custom-fabrication.jpg`,
    imagePosition: 'center',
    imageAlt: 'Finished custom aluminum profile on the fabrication bench',
    imageFirst: false,
  },
];

function CapabilitySection({ cap }: { cap: Capability }) {
  const ref = useRef<HTMLElement>(null);
  const inView = useInView(ref);
  // Remount animated nodes on each enter so CSS @keyframes always replay
  const [enterKey, setEnterKey] = useState(0);

  useEffect(() => {
    if (inView) setEnterKey((k) => k + 1);
  }, [inView]);

  const mediaSide = cap.imageFirst ? 'mk-cap-media-from-left' : 'mk-cap-media-from-right';
  const textClass = inView ? 'mk-cap-text mk-cap-text-active' : 'mk-cap-text';
  const mediaClass = inView
    ? `mk-cap-media mk-cap-media-active ${mediaSide}`
    : `mk-cap-media ${mediaSide}`;

  // ~45/55 text/image (accounts for column gap)
  const gridCols = cap.imageFirst
    ? 'md:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]'
    : 'md:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]';

  return (
    <section ref={ref} className="py-8 md:py-9">
      <div
        className={`grid items-center gap-6 md:gap-16 lg:gap-20 ${gridCols}`}
      >
        <div className={cap.imageFirst ? 'order-1' : 'order-1 md:order-2'}>
          <div key={`media-${enterKey}`} className={mediaClass}>
            <div className="mk-cap-media-frame overflow-hidden rounded-[4px] bg-[#e6e8eb]">
              <img
                src={cap.imageSrc}
                alt={cap.imageAlt}
                className="mk-cap-media-img h-full w-full object-cover"
                style={{ objectPosition: cap.imagePosition }}
                loading="lazy"
              />
            </div>
          </div>
        </div>
        <div className={cap.imageFirst ? 'order-2' : 'order-2 md:order-1'}>
          <div key={`text-${enterKey}`} className={`${textClass} flex flex-col justify-center`}>
            <p className="font-display text-[2rem] font-extrabold leading-none text-metals-accent md:text-[2.35rem]">
              {cap.n}
            </p>
            <h2 className="mt-2 font-display text-[1.65rem] font-bold uppercase tracking-tight text-metals-ink md:text-[1.85rem]">
              {cap.title}
            </h2>
            <p className="mt-3 max-w-[470px] text-base leading-relaxed text-metals-steel/80 md:text-[1.05rem] md:leading-[1.65]">
              {cap.description}
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}

function CtaBand() {
  const ctaRef = useRef<HTMLElement>(null);
  const inView = useInView(ctaRef);
  const [enterKey, setEnterKey] = useState(0);

  useEffect(() => {
    if (inView) setEnterKey((k) => k + 1);
  }, [inView]);

  return (
    <section
      ref={ctaRef}
      className="mk-cap-cta mb-8 mt-12 rounded-[4px] md:mb-10 md:mt-14"
    >
      <div
        key={enterKey}
        className={
          inView
            ? 'mk-cap-text mk-cap-text-active px-6 py-8 md:px-9 md:py-9'
            : 'mk-cap-text px-6 py-8 md:px-9 md:py-9'
        }
      >
        <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-metals-accent md:text-xs">
          Custom metal fabrication
        </p>
        <h2 className="mt-2.5 font-display text-2xl font-bold tracking-tight text-white md:text-[1.75rem]">
          Have a project in mind?
        </h2>
        <p className="mt-2.5 max-w-xl text-base leading-relaxed text-white/65">
          Send us your drawings or specifications and let’s discuss your project.
        </p>
        <Link to="/quote" className="mk-btn-primary mt-6">
          Request a Quote
        </Link>
      </div>
    </section>
  );
}

export default function HowItWorks() {
  return (
    <div className="overflow-x-clip">
      <PageHeader
        eyebrow="Shop"
        title="Capabilities"
        description="In-house fabrication from flat sheet to finished architectural components."
        container="wide"
      />

      <div className="mk-container-wide pt-12 md:pt-14">
        {CAPABILITIES.map((cap, i) => (
          <div key={cap.n}>
            <CapabilitySection cap={cap} />
            {i < CAPABILITIES.length - 1 ? (
              <div className="mk-cap-divider my-6 md:my-7" aria-hidden />
            ) : null}
          </div>
        ))}

        <CtaBand />
      </div>
    </div>
  );
}
