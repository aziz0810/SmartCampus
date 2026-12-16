import Link from "next/link";

export function BrandLink() {
  return (
    <Link href="/" className="brand-link" aria-label="SmartCampus AI, retour à l’accueil">
      <svg viewBox="0 0 40 40" width="34" height="34" aria-hidden="true">
        <circle cx="20" cy="20" r="10.5" className="brand-globe" />
        <path d="M9.5 20h21M20 9.5c4 3 4 18 0 21M20 9.5c-4 3-4 18 0 21" className="brand-lines" />
        <ellipse cx="20" cy="20" rx="17.5" ry="5.6" transform="rotate(-24 20 20)" className="brand-orbit" />
      </svg>
      <span>
        SmartCampus <b>AI</b>
      </span>
    </Link>
  );
}
