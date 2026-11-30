import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import type { CatalogProduct } from '@/lib/api';
import ProductOutline from '@/components/ProductOutline';

type Props = {
  product: CatalogProduct;
  className?: string;
};

export default function ProductCard({ product, className = '' }: Props) {
  const [imgFailed, setImgFailed] = useState(false);
  const [imgLoaded, setImgLoaded] = useState(false);
  const imgRef = useRef<HTMLImageElement>(null);
  const showPhoto = Boolean(product.image_url) && !imgFailed;

  useEffect(() => {
    setImgFailed(false);
    const img = imgRef.current;
    if (img && img.complete && img.naturalWidth > 0) {
      setImgLoaded(true);
    } else {
      setImgLoaded(false);
    }
  }, [product.image_url]);

  return (
    <Link
      to={`/catalog/${product.slug}`}
      className={`mk-product-card group ${className}`}
    >
      <div className="relative aspect-[4/3] overflow-hidden rounded-t-[4px] bg-[#eef0f2]">
        {showPhoto ? (
          <>
            {!imgLoaded && (
              <div
                className="absolute inset-0 animate-pulse bg-[#e6e8ec]"
                aria-hidden
              />
            )}
            <img
              ref={imgRef}
              src={product.image_url!}
              alt=""
              loading="eager"
              decoding="async"
              onLoad={() => setImgLoaded(true)}
              onError={() => setImgFailed(true)}
              className={`h-full w-full object-cover transition-[transform,opacity] duration-[250ms] ease-out group-hover:scale-[1.02] ${
                imgLoaded ? 'opacity-100' : 'opacity-0'
              }`}
            />
          </>
        ) : (
          <div className="absolute inset-0 p-6">
            <ProductOutline />
          </div>
        )}
      </div>
      <div className="flex flex-1 flex-col px-5 pb-5 pt-4">
        {product.category && (
          <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-metals-accent">
            {product.category.name}
          </p>
        )}
        <h3 className="mt-1.5 font-display text-[1.05rem] font-bold uppercase leading-snug tracking-tight text-metals-ink md:text-lg">
          {product.name}
        </h3>
        {product.short_description && (
          <p className="mt-2 line-clamp-2 text-sm leading-relaxed text-metals-steel/65">
            {product.short_description}
          </p>
        )}
        <span className="mt-auto inline-flex items-center gap-1 pt-5 text-[11px] font-bold uppercase tracking-[0.12em] text-metals-accent">
          View Details
          <span
            aria-hidden
            className="transition-transform duration-[250ms] ease-out group-hover:translate-x-1"
          >
            →
          </span>
        </span>
      </div>
    </Link>
  );
}
