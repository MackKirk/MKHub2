import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import MediaStage from '@/components/MediaStage';
import ProductOutline from '@/components/ProductOutline';
import { getSectionView } from '@/components/sectionViews';
import { api, type CatalogProduct } from '@/lib/api';

function formatSpecValue(v: unknown): string {
  if (Array.isArray(v)) return v.map(String).join(', ');
  if (v && typeof v === 'object') return JSON.stringify(v);
  return String(v ?? '');
}

function isDownloadEntry(key: string, value: unknown): string | null {
  const k = key.toLowerCase();
  if (!/(download|drawing|dxf|pdf|file|cad)/.test(k)) return null;
  if (typeof value === 'string' && /^https?:\/\//i.test(value)) return value;
  if (value && typeof value === 'object' && 'url' in value) {
    const url = (value as { url?: unknown }).url;
    if (typeof url === 'string' && /^https?:\/\//i.test(url)) return url;
  }
  return null;
}

export default function CatalogDetail() {
  const { slug } = useParams();
  const [product, setProduct] = useState<CatalogProduct | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    if (!slug) return;
    setImgFailed(false);
    api<CatalogProduct>('GET', `/public/metals/catalog/${encodeURIComponent(slug)}`)
      .then(setProduct)
      .catch((e) => setError(e.message || 'Not found'));
  }, [slug]);

  if (error) {
    return (
      <div className="mk-container-narrow py-16">
        <p className="text-red-600">{error}</p>
        <Link to="/catalog" className="mt-4 inline-block text-metals-accent hover:underline">
          ← Back to products
        </Link>
      </div>
    );
  }

  if (!product) {
    return <div className="mk-container-narrow py-16 text-sm text-metals-steel/70">Loading…</div>;
  }

  const quoteParams = new URLSearchParams({
    product: product.slug,
    product_id: product.id,
    name: product.name,
  });
  const orderParams = new URLSearchParams({
    product: product.slug,
    product_id: product.id,
    name: product.name,
  });

  const sectionView = getSectionView(product.slug);
  const specs = product.specs && typeof product.specs === 'object' ? product.specs : null;
  const specEntries = specs
    ? Object.entries(specs).filter(([, v]) => {
        if (v == null || v === '') return false;
        if (Array.isArray(v) && v.length === 0) return false;
        return true;
      })
    : [];
  const downloads = specs
    ? Object.entries(specs)
        .map(([k, v]) => {
          const url = isDownloadEntry(k, v);
          return url ? { key: k, url } : null;
        })
        .filter(Boolean) as { key: string; url: string }[]
    : [];
  const tableEntries = specEntries.filter(([k, v]) => !isDownloadEntry(k, v));
  const showPhoto = Boolean(product.image_url) && !imgFailed;

  return (
    <div>
      <div className="border-b border-metals-mist bg-white">
        <div className="mk-container-wide py-3 text-sm text-metals-steel/60">
          <Link to="/" className="hover:text-metals-ink">
            Home
          </Link>
          <span className="mx-2">/</span>
          <Link to="/catalog" className="hover:text-metals-ink">
            Products
          </Link>
          <span className="mx-2">/</span>
          <span className="text-metals-accent">{product.name}</span>
        </div>
      </div>

      <section className="mk-container-wide py-10 md:py-14">
        <div className="grid gap-10 md:grid-cols-2 md:items-start">
          <MediaStage aspect="square" className="border border-metals-mist bg-[#eceef0]">
            {showPhoto ? (
              <img
                src={product.image_url!}
                alt=""
                className="absolute inset-0 h-full w-full object-cover"
                onError={() => setImgFailed(true)}
              />
            ) : (
              <div className="absolute inset-0 p-10">
                <ProductOutline />
              </div>
            )}
          </MediaStage>

          <div>
            {product.category && (
              <p className="text-xs font-semibold uppercase tracking-wider text-metals-accent">
                {product.category.name}
              </p>
            )}
            <div className="mt-2 flex w-full items-center gap-3">
              <h1 className="shrink-0 font-display text-4xl font-extrabold uppercase tracking-tight">
                {product.name}
              </h1>
              <span className="mk-section-rule" aria-hidden />
            </div>
            {product.short_description && (
              <p className="mt-4 text-metals-steel/80">{product.short_description}</p>
            )}
            {product.description && (
              <p className="mt-4 whitespace-pre-wrap text-sm leading-relaxed text-metals-steel/75">
                {product.description}
              </p>
            )}
            <div className="mt-8 flex flex-wrap gap-3">
              <Link to={`/quote?${quoteParams.toString()}`} className="mk-btn-primary">
                Request a Quote
              </Link>
              {product.is_online_purchasable ? (
                <Link to={`/orders?${orderParams.toString()}`} className="mk-btn-outline">
                  Add to order
                </Link>
              ) : null}
            </div>
          </div>
        </div>
      </section>

      {(sectionView || tableEntries.length > 0 || downloads.length > 0) && (
        <section className="border-y border-metals-mist bg-metals-paper/80">
          <div className="mk-container-wide grid gap-10 py-12 md:grid-cols-2">
            {sectionView && (
              <div>
                <p className="text-xs font-semibold uppercase tracking-wider text-metals-steel/50">
                  Section View
                </p>
                <div className="mt-4 flex aspect-[3/2] items-center justify-center border border-metals-mist bg-white p-8">
                  {sectionView}
                </div>
              </div>
            )}
            {(tableEntries.length > 0 || downloads.length > 0) && (
              <div className={sectionView ? '' : 'md:col-span-2'}>
                <p className="text-xs font-semibold uppercase tracking-wider text-metals-steel/50">
                  Specifications
                </p>
                {tableEntries.length > 0 && (
                  <table className="mt-4 w-full border border-metals-mist bg-white text-sm">
                    <tbody>
                      {tableEntries.map(([k, v]) => (
                        <tr key={k} className="border-b border-metals-mist last:border-0">
                          <th className="w-1/3 bg-metals-mist/40 px-4 py-3 text-left font-semibold capitalize text-metals-ink">
                            {k.replace(/_/g, ' ')}
                          </th>
                          <td className="px-4 py-3 text-metals-steel/80">{formatSpecValue(v)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                {downloads.length > 0 && (
                  <ul className="mt-4 space-y-2 text-sm">
                    {downloads.map((d) => (
                      <li key={d.key}>
                        <a
                          href={d.url}
                          target="_blank"
                          rel="noreferrer"
                          className="font-semibold text-metals-accent hover:underline"
                        >
                          Download {d.key.replace(/_/g, ' ')}
                        </a>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        </section>
      )}

      <section className="mk-quote-band">
        <div className="mk-container-wide flex flex-col items-start justify-between gap-6 py-12 md:flex-row md:items-center">
          <div>
            <h2 className="font-display text-2xl font-bold tracking-tight md:text-3xl">
              Request a Quote
            </h2>
            <p className="mt-2 text-sm text-white/70">
              Get pricing and fabrication details for {product.name} for your next project.
            </p>
          </div>
          <Link to={`/quote?${quoteParams.toString()}`} className="mk-btn-primary shrink-0">
            Request a Quote
          </Link>
        </div>
      </section>
    </div>
  );
}
