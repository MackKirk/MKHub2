type Props = {
  title: string;
  description: string;
  className?: string;
  /** Optional future manufacturing photo */
  imageSrc?: string | null;
  /** CSS object-position for tighter crops (e.g. avoid bright edges) */
  imagePosition?: string;
};

/** Editorial process card — distinct from catalog ProductCard. */
export default function CapabilityCard({
  title,
  description,
  className = '',
  imageSrc = null,
  imagePosition = 'center',
}: Props) {
  return (
    <article className={`mk-capability-card ${className}`}>
      <div className="mk-capability-media relative aspect-[16/10] overflow-hidden bg-[#1c1e22]">
        <div className="mk-capability-media-inner absolute inset-0">
          {imageSrc ? (
            <img
              src={imageSrc}
              alt=""
              className="h-full w-full scale-[1.02] object-cover"
              style={{ objectPosition: imagePosition }}
            />
          ) : (
            <div className="h-full w-full bg-gradient-to-br from-[#2a2d31] via-[#3a3e44] to-[#1c1e22]" />
          )}
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-1/2 bg-gradient-to-t from-[#1c1e22]/60 to-transparent" />
          <p className="pointer-events-none absolute bottom-4 left-4 font-display text-xs font-bold uppercase tracking-[0.16em] text-white/75">
            {title}
          </p>
        </div>
      </div>
      <div className="flex flex-1 flex-col bg-[#1c1e22] px-5 py-5 text-white">
        <span className="mk-capability-accent" aria-hidden />
        <h3 className="mt-3 font-display text-xl font-bold uppercase tracking-tight">{title}</h3>
        <p className="mt-2 text-sm leading-relaxed text-white/65">{description}</p>
      </div>
    </article>
  );
}
