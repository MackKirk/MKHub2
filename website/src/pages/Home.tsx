import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import CapabilityCard from '@/components/CapabilityCard';
import HomeProductsGrid from '@/components/HomeProductsGrid';
import ScrollFabricationHero from '@/components/ScrollFabricationHero';
import StaggeredCardGrid from '@/components/StaggeredCardGrid';
import { api, type CatalogProduct, type CatalogResponse } from '@/lib/api';

const CAP_BASE = `${import.meta.env.BASE_URL}assets/media/capabilities`;

const CAPABILITIES = [
  {
    title: 'Shearing',
    description: 'Flat sheet cut to length for architectural profiles and trim runs.',
    imageSrc: `${CAP_BASE}/shearing.jpg`,
    imagePosition: 'center',
  },
  {
    title: 'Forming',
    description: 'Brake and roll forming for flashings, panels, and custom bends.',
    imageSrc: `${CAP_BASE}/forming.jpg`,
    // Bias crop away from the bright sheet edge on the left
    imagePosition: '68% center',
  },
  {
    title: 'Custom fabrication',
    description: 'Profiles formed to your drawing — gauge, colour, and run lengths.',
    imageSrc: `${CAP_BASE}/custom-fabrication.jpg`,
    imagePosition: 'center',
  },
];

export default function Home() {
  const [products, setProducts] = useState<CatalogProduct[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api<CatalogResponse>('GET', '/public/metals/catalog')
      .then((res) => {
        if (cancelled) return;
        setProducts((res.items || []).slice(0, 6));
        setError(null);
      })
      .catch((e) => {
        if (cancelled) return;
        setProducts([]);
        setError(e.message || 'Unable to load products');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div>
      <ScrollFabricationHero />

      <section className="bg-[#f5f6f7]">
        <div className="mk-container-wide py-16 md:py-24">
          <div className="flex w-full items-center gap-3">
            <h2 className="shrink-0 font-display text-3xl font-bold tracking-tight text-metals-ink md:text-[2.5rem]">
              Our Products
            </h2>
            <span className="mk-section-rule" aria-hidden />
          </div>
          <div className="mt-4 flex flex-wrap items-end justify-between gap-4">
            <p className="max-w-xl text-[15px] leading-relaxed text-metals-steel/70 md:text-base">
              Architectural sheet metal profiles fabricated to your project requirements.
            </p>
            <Link to="/catalog" className="mk-section-link">
              Full catalog
              <span className="mk-section-link-arrow" aria-hidden>
                →
              </span>
            </Link>
          </div>

          {loading && (
            <div className="mt-12 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
              {Array.from({ length: 3 }).map((_, i) => (
                <div
                  key={i}
                  className="aspect-[4/3] animate-pulse rounded-[4px] border border-[#dfe2e6] bg-white"
                />
              ))}
            </div>
          )}

          {!loading && error && (
            <div className="mt-12 rounded-[4px] border border-[#dfe2e6] bg-white p-8">
              <p className="text-sm text-metals-steel/75">
                Products could not be loaded right now. You can still browse the catalog or request a
                quote.
              </p>
              <div className="mt-4 flex flex-wrap gap-3">
                <Link to="/catalog" className="mk-btn-outline">
                  Explore Products
                </Link>
                <Link to="/quote" className="mk-btn-primary">
                  Request a Quote
                </Link>
              </div>
            </div>
          )}

          {!loading && !error && products.length === 0 && (
            <div className="mt-12 rounded-[4px] border border-[#dfe2e6] bg-white p-8">
              <p className="text-sm text-metals-steel/75">
                Catalog products will appear here once published. Need something custom now?
              </p>
              <div className="mt-4 flex flex-wrap gap-3">
                <Link to="/catalog" className="mk-btn-outline">
                  Explore Products
                </Link>
                <Link to="/quote" className="mk-btn-primary">
                  Request a Quote
                </Link>
              </div>
            </div>
          )}

          {!loading && !error && products.length > 0 && <HomeProductsGrid products={products} />}
        </div>
      </section>

      <section className="border-y border-[#e6e8eb] bg-white">
        <div className="mk-container-wide py-16 md:py-24">
          <div className="flex w-full items-center gap-3">
            <h2 className="shrink-0 font-display text-3xl font-bold tracking-tight text-metals-ink md:text-[2.5rem]">
              Our Capabilities
            </h2>
            <span className="mk-section-rule" aria-hidden />
          </div>
          <div className="mt-4 flex flex-wrap items-end justify-between gap-4">
            <p className="max-w-xl text-[15px] leading-relaxed text-metals-steel/70 md:text-base">
              In-house fabrication, from flat sheet to finished architectural components.
            </p>
            <Link to="/how-it-works" className="mk-section-link">
              Learn more
              <span className="mk-section-link-arrow" aria-hidden>
                →
              </span>
            </Link>
          </div>

          <StaggeredCardGrid
            items={CAPABILITIES}
            getKey={(cap) => cap.title}
            renderItem={(cap) => (
              <CapabilityCard
                title={cap.title}
                description={cap.description}
                imageSrc={cap.imageSrc}
                imagePosition={cap.imagePosition}
              />
            )}
          />
        </div>
      </section>

      <section className="mk-quote-band">
        <div className="mk-container-wide flex flex-col items-start justify-between gap-6 py-14 md:flex-row md:items-center">
          <div>
            <h2 className="font-display text-3xl font-bold tracking-tight">Ready to get started?</h2>
            <p className="mt-2 max-w-xl text-white/70">
              Request a quote with your profile type, measurements, or drawing — we fabricate to the
              job.
            </p>
          </div>
          <Link to="/quote" className="mk-btn-primary shrink-0">
            Request a Quote
          </Link>
        </div>
      </section>
    </div>
  );
}
