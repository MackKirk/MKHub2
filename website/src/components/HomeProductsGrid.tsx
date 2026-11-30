import { useEffect } from 'react';
import ProductCard from '@/components/ProductCard';
import StaggeredCardGrid from '@/components/StaggeredCardGrid';
import type { CatalogProduct } from '@/lib/api';

type Props = {
  products: CatalogProduct[];
  className?: string;
};

/** Product grid with eager image preloading + shared row-staggered entrance. */
export default function HomeProductsGrid({
  products,
  className = 'mt-12 grid gap-5 sm:grid-cols-2 lg:grid-cols-3',
}: Props) {
  const productsKey = products.map((p) => p.id).join(',');

  // Preload product images as soon as the list arrives so they are decoded before rows enter
  useEffect(() => {
    for (const p of products) {
      if (!p.image_url) continue;
      const img = new Image();
      img.decoding = 'async';
      img.src = p.image_url;
    }
  }, [productsKey, products]);

  return (
    <StaggeredCardGrid
      items={products}
      getKey={(p) => p.id}
      renderItem={(p) => <ProductCard product={p} />}
      className={className}
    />
  );
}
