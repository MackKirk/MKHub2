import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import PageHeader from '@/components/PageHeader';
import HomeProductsGrid from '@/components/HomeProductsGrid';
import { api, type CatalogProduct, type CatalogResponse } from '@/lib/api';

export default function Catalog() {
  const [data, setData] = useState<CatalogResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState('');
  const [category, setCategory] = useState('all');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    const params = new URLSearchParams();
    if (q.trim()) params.set('q', q.trim());
    if (category !== 'all') params.set('category', category);
    api<CatalogResponse>('GET', `/public/metals/catalog?${params.toString()}`)
      .then((res) => {
        if (!cancelled) {
          setData(res);
          setError(null);
        }
      })
      .catch((e) => {
        if (!cancelled) {
          setData(null);
          setError(e.message || 'Failed to load catalog');
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [q, category]);

  const items: CatalogProduct[] = useMemo(() => data?.items || [], [data]);

  return (
    <div>
      <PageHeader
        variant="light"
        container="wide"
        title="Products"
        description="Architectural sheet metal products for commercial and institutional buildings."
        actions={
          <Link to="/quote" className="mk-btn-primary">
            Request a Quote
          </Link>
        }
      />

      <section className="mk-container-wide py-10">
        <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => setCategory('all')}
              className={`mk-chip ${category === 'all' ? 'mk-chip-active' : 'mk-chip-idle'}`}
            >
              All
            </button>
            {(data?.categories || []).map((c) => (
              <button
                key={c.slug}
                type="button"
                onClick={() => setCategory(c.slug)}
                className={`mk-chip ${category === c.slug ? 'mk-chip-active' : 'mk-chip-idle'}`}
              >
                {c.name}
              </button>
            ))}
          </div>
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search products"
            className="w-full rounded-none border border-metals-mist bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-metals-accent/30 md:w-64"
          />
        </div>

        {loading && (
          <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="aspect-[4/3] animate-pulse border border-metals-mist bg-white" />
            ))}
          </div>
        )}

        {error && (
          <div className="mt-10 border border-metals-mist bg-white p-8">
            <p className="text-sm text-red-600">{error}</p>
            <Link to="/quote" className="mk-btn-primary mt-4">
              Request a Quote
            </Link>
          </div>
        )}

        {!loading && !error && items.length === 0 && (
          <div className="mt-10 border border-metals-mist bg-white p-8">
            <p className="text-sm text-metals-steel/70">
              No published products match this filter.{' '}
              <Link to="/quote" className="text-metals-accent underline">
                Request a custom quote
              </Link>
              .
            </p>
          </div>
        )}

        {!loading && !error && items.length > 0 && (
          <HomeProductsGrid
            products={items}
            className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
          />
        )}
      </section>

      <section className="mk-quote-band">
        <div className="mk-container-wide flex flex-col items-start justify-between gap-6 py-12 md:flex-row md:items-center">
          <div>
            <h2 className="font-display text-2xl font-bold tracking-tight md:text-3xl">
              Request a Quote
            </h2>
            <p className="mt-2 text-sm text-white/70">
              Send us your project details for a competitive, custom quote.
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
