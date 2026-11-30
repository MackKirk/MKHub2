import { Link } from 'react-router-dom';
import PageHeader from '@/components/PageHeader';

export default function Privacy() {
  return (
    <div>
      <PageHeader
        container="narrow"
        eyebrow="Legal"
        title="Privacy policy"
        description="How Mack Kirk Metals handles your account and job details."
      />
      <div className="mk-container-narrow space-y-5 py-14 text-sm leading-relaxed text-metals-steel/85">
        <p>
          We collect information you provide when registering or submitting estimates and orders —
          such as name, company, email, phone, project details, and uploaded drawings — so we can
          quote, produce, and communicate about your work.
        </p>
        <p>
          Account data and submissions are used for Mack Kirk Metals operations (estimating, shop
          production, delivery/pickup coordination) and related customer support. We do not sell your
          personal information.
        </p>
        <p>
          Files and notes you upload may be stored in our systems and visible to authorized Mack Kirk
          staff. Keep passwords confidential; use the reset flow if you believe your account was
          compromised.
        </p>
        <p>
          This page is a placeholder privacy notice for the Metals website. For privacy questions,
          email{' '}
          <a href="mailto:metals@mackkirk.com" className="text-metals-accent underline">
            metals@mackkirk.com
          </a>{' '}
          or{' '}
          <a href="mailto:info@mackkirk.com" className="text-metals-accent underline">
            info@mackkirk.com
          </a>
          , or call (604) 258-7121.
        </p>
        <p>
          See also our{' '}
          <Link to="/terms" className="text-metals-accent underline">
            Terms of use
          </Link>
          .
        </p>
      </div>
    </div>
  );
}
