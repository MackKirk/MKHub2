/** Generic sheet-metal outline for catalog cards — not product-specific. */
export default function ProductOutline({ className = '' }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 160 120"
      className={`h-full w-full text-metals-steel/45 ${className}`}
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden
    >
      <rect x="8" y="8" width="144" height="104" fill="#e8eaed" />
      <path
        d="M28 78 L52 42 L88 42 L112 78 L88 78 L76 58 L64 78 Z"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinejoin="round"
      />
      <path d="M40 88 H120" stroke="currentColor" strokeWidth="1" opacity="0.35" />
    </svg>
  );
}
