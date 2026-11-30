import { useRef } from 'react';
import { Link } from 'react-router-dom';
import PageHeader from '@/components/PageHeader';
import { useInViewOnce } from '@/hooks/useInViewOnce';

const SHOP_IMAGE = `${import.meta.env.BASE_URL}assets/media/contact/workshop.jpg`;
const MAPS_URL =
  'https://www.google.com/maps/search/?api=1&query=9552+198+St+Langley+BC+V1M+3C8';

export default function Contact() {
  const bodyRef = useRef<HTMLElement>(null);
  const bodyInView = useInViewOnce(bodyRef);

  return (
    <div>
      <PageHeader
        eyebrow="Langley shop"
        title="Contact"
        description="Reach the metals shop, or send job details online for a quote."
        container="wide"
      />

      <section ref={bodyRef} className="mk-container-wide py-12 md:py-14">
        <div className="grid items-start gap-10 md:grid-cols-[minmax(0,0.95fr)_minmax(0,1.15fr)] md:gap-12 lg:gap-16">
          <div className="min-w-0">
            <div
              className={
                bodyInView
                  ? 'mk-section-block mk-section-block-active mk-section-block-1'
                  : 'mk-section-block'
              }
            >
              <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-metals-accent">
                Visit our shop
              </p>
              <p className="mt-3 font-display text-xl font-bold tracking-tight text-metals-ink md:text-2xl">
                9552 – 198 St
              </p>
              <p className="mt-1 text-metals-steel/80">Langley BC V1M 3C8</p>
              <a
                href={MAPS_URL}
                target="_blank"
                rel="noreferrer"
                className="mk-section-link mt-4"
              >
                Get directions
                <span className="mk-section-link-arrow" aria-hidden>
                  →
                </span>
              </a>
            </div>

            <div
              className={`mt-10 border-t border-[#e6e8eb] pt-8 ${
                bodyInView
                  ? 'mk-section-block mk-section-block-active mk-section-block-2'
                  : 'mk-section-block'
              }`}
            >
              <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-metals-accent">
                Get in touch
              </p>
              <ul className="mt-4 space-y-3">
                <li>
                  <p className="text-xs font-semibold uppercase tracking-wider text-metals-steel/50">
                    Telephone
                  </p>
                  <a
                    href="tel:+16042587121"
                    className="mt-1 inline-block text-lg font-semibold text-metals-ink transition-colors hover:text-metals-accent"
                  >
                    (604) 258-7121
                  </a>
                </li>
                <li>
                  <p className="text-xs font-semibold uppercase tracking-wider text-metals-steel/50">
                    Metals email
                  </p>
                  <a
                    href="mailto:metals@mackkirk.com"
                    className="mt-1 inline-block text-metals-ink transition-colors hover:text-metals-accent"
                  >
                    metals@mackkirk.com
                  </a>
                </li>
                <li>
                  <p className="text-xs font-semibold uppercase tracking-wider text-metals-steel/50">
                    Main office
                  </p>
                  <a
                    href="mailto:info@mackkirk.com"
                    className="mt-1 inline-block text-metals-ink transition-colors hover:text-metals-accent"
                  >
                    info@mackkirk.com
                  </a>
                </li>
              </ul>
            </div>

            <div
              className={`mt-10 border-t border-[#e6e8eb] pt-8 ${
                bodyInView
                  ? 'mk-section-block mk-section-block-active mk-section-block-3'
                  : 'mk-section-block'
              }`}
            >
              <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-metals-accent">
                Project inquiries
              </p>
              <p className="mt-3 max-w-md text-base leading-relaxed text-metals-steel/80">
                Prefer to send drawings and run lengths online? Submit a quote request or place an
                order and we’ll follow up from the shop.
              </p>
              <div className="mt-6 flex flex-wrap gap-3">
                <Link to="/quote" className="mk-btn-primary">
                  Request a Quote
                </Link>
                <Link to="/orders" className="mk-btn-outline">
                  Place an order
                </Link>
              </div>
            </div>
          </div>

          <div className="min-w-0">
            <div
              className={`group overflow-hidden rounded-[4px] border border-[#dfe2e6] bg-[#e6e8eb] ${
                bodyInView ? 'mk-media-reveal mk-media-reveal-active' : 'mk-media-reveal'
              }`}
            >
              <div className="relative aspect-[4/3] w-full md:aspect-auto md:h-[min(470px,62vh)]">
                <img
                  src={SHOP_IMAGE}
                  alt="Mack Kirk Metals sheet metal fabrication workshop in Langley"
                  className="absolute inset-0 h-full w-full object-cover object-[center_55%] transition-transform duration-[300ms] ease-out group-hover:scale-[1.02] motion-reduce:transition-none motion-reduce:group-hover:scale-100"
                />
                <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-[#1c1e22]/85 via-[#1c1e22]/40 to-transparent px-5 pb-5 pt-20">
                  <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-white/75">
                    Langley BC
                  </p>
                  <p className="mt-1 font-display text-lg font-bold uppercase tracking-tight text-white">
                    In-house fabrication
                  </p>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
