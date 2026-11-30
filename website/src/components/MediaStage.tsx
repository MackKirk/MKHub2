import { useState, type ReactNode } from 'react';

type Aspect = 'video' | 'square' | 'portrait' | 'wide';

const aspectClass: Record<Aspect, string> = {
  video: 'aspect-video',
  square: 'aspect-square',
  portrait: 'aspect-[3/4]',
  wide: 'aspect-[16/10]',
};

type Props = {
  aspect?: Aspect;
  className?: string;
  children?: ReactNode;
  /** Shown while waiting / as empty state */
  placeholder?: ReactNode;
  src?: string | null;
  alt?: string;
  objectPosition?: string;
  onErrorFallback?: ReactNode;
};

export default function MediaStage({
  aspect = 'video',
  className = '',
  children,
  placeholder,
  src,
  alt = '',
  objectPosition = 'center',
  onErrorFallback,
}: Props) {
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);

  const showImage = Boolean(src) && !failed && !children;

  return (
    <div
      className={`relative overflow-hidden bg-metals-mist/50 ${aspectClass[aspect]} ${className}`}
    >
      {!loaded && !children && !failed && (
        <div className="absolute inset-0 flex items-center justify-center bg-metals-steel/10">
          {placeholder ?? null}
        </div>
      )}
      {showImage && (
        <img
          src={src!}
          alt={alt}
          className={`h-full w-full object-cover transition-opacity duration-300 ${
            loaded ? 'opacity-100' : 'opacity-0'
          }`}
          style={{ objectPosition }}
          onLoad={() => setLoaded(true)}
          onError={() => {
            setFailed(true);
            setLoaded(true);
          }}
        />
      )}
      {failed && (onErrorFallback ?? placeholder)}
      {children}
    </div>
  );
}
