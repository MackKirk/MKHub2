import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import { ApiError, api, apiBlob, triggerBlobDownload, type Submission } from '@/lib/api';

function statusBadgeClass(status: string): string {
  switch (status) {
    case 'new':
      return 'border-slate-200 bg-slate-100 text-slate-800';
    case 'in_review':
      return 'border-amber-200 bg-amber-50 text-amber-800';
    case 'quoted':
      return 'border-blue-200 bg-blue-50 text-blue-800';
    case 'confirmed':
    case 'in_production':
      return 'border-indigo-200 bg-indigo-50 text-indigo-800';
    case 'ready':
    case 'shipped':
      return 'border-emerald-200 bg-emerald-50 text-emerald-800';
    case 'cancelled':
      return 'border-red-200 bg-red-50 text-red-700';
    default:
      return 'border-metals-mist bg-metals-fog text-metals-steel';
  }
}

export default function AccountSubmission() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [row, setRow] = useState<Submission | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  useEffect(() => {
    if (!id) return;
    api<Submission>('GET', `/portal/metals/submissions/${encodeURIComponent(id)}`)
      .then(setRow)
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) {
          navigate('/login', { replace: true, state: { from: `/account/submissions/${id}` } });
          return;
        }
        setError(e.message || 'Not found');
      });
  }, [id, navigate]);

  async function handleDownload(fileId: string, originalName?: string | null) {
    if (!row) return;
    setDownloadingId(fileId);
    try {
      const blob = await apiBlob(
        `/portal/metals/submissions/${encodeURIComponent(row.id)}/files/${encodeURIComponent(fileId)}`,
      );
      triggerBlobDownload(blob, originalName || `attachment-${fileId}`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        navigate('/login', { replace: true, state: { from: `/account/submissions/${row.id}` } });
        return;
      }
      toast.error(e instanceof ApiError ? e.message : 'Unable to download file');
    } finally {
      setDownloadingId(null);
    }
  }

  if (error) {
    return (
      <div className="mk-container-narrow py-12">
        <p role="alert" className="text-red-600">
          {error}
        </p>
        <Link to="/account" className="mt-4 inline-block text-metals-accent hover:underline">
          ← Back to Customer Portal
        </Link>
      </div>
    );
  }

  if (!row) {
    return <div className="mk-container-narrow py-12 text-sm text-metals-steel/70">Loading…</div>;
  }

  const isOrder = row.kind === 'order';
  const deliveryLabel =
    row.delivery_method === 'delivery'
      ? 'Delivery'
      : row.delivery_method === 'pickup'
        ? 'Shop Pickup'
        : null;

  return (
    <div className="mk-container-narrow py-12">
      <Link to="/account" className="text-sm font-medium text-metals-accent hover:underline">
        ← Back to Customer Portal
      </Link>

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <h1 className="font-mono text-3xl font-extrabold tracking-tight text-metals-ink">
          {row.submission_code}
        </h1>
        <span
          className={`inline-flex items-center rounded-[3px] border px-2.5 py-0.5 text-xs font-semibold uppercase tracking-wider ${
            isOrder
              ? 'border-metals-red/30 bg-metals-red/[0.06] text-metals-red'
              : 'border-metals-mist bg-metals-fog text-metals-steel'
          }`}
        >
          {isOrder ? 'Order Request' : 'Estimate Request'}
        </span>
        <span
          className={`inline-flex items-center rounded-[3px] border px-2.5 py-0.5 text-xs font-semibold ${statusBadgeClass(
            row.status,
          )}`}
        >
          {row.status_label}
        </span>
      </div>

      {row.created_at ? (
        <p className="mt-1.5 text-xs text-metals-steel/65">
          Submitted {new Date(row.created_at).toLocaleString()}
        </p>
      ) : null}

      <div className="mt-8 rounded-[4px] border border-metals-mist bg-white p-5 text-sm">
        <dl className="grid gap-4 sm:grid-cols-2">
          <div>
            <dt className="text-xs font-semibold uppercase tracking-wider text-metals-steel/55">
              Contact
            </dt>
            <dd className="mt-1 text-metals-ink">
              {row.contact_name}
              <span className="block text-xs text-metals-steel/80">{row.contact_email}</span>
              {row.contact_phone ? (
                <span className="block text-xs text-metals-steel/80">{row.contact_phone}</span>
              ) : null}
            </dd>
          </div>

          {row.company_name ? (
            <div>
              <dt className="text-xs font-semibold uppercase tracking-wider text-metals-steel/55">
                Company
              </dt>
              <dd className="mt-1 text-metals-ink">{row.company_name}</dd>
            </div>
          ) : null}

          {row.project_po ? (
            <div>
              <dt className="text-xs font-semibold uppercase tracking-wider text-metals-steel/55">
                Project / PO
              </dt>
              <dd className="mt-1 text-metals-ink">{row.project_po}</dd>
            </div>
          ) : null}

          {deliveryLabel ? (
            <div>
              <dt className="text-xs font-semibold uppercase tracking-wider text-metals-steel/55">
                Fulfillment
              </dt>
              <dd className="mt-1 text-metals-ink">
                {deliveryLabel}
                {row.delivery_method === 'delivery' && row.delivery_address ? (
                  <span className="mt-0.5 block whitespace-pre-line text-xs text-metals-steel/80">
                    {row.delivery_address}
                  </span>
                ) : null}
              </dd>
            </div>
          ) : null}
        </dl>

        {row.notes ? (
          <div className="mt-5 border-t border-metals-mist pt-4">
            <p className="text-xs font-semibold uppercase tracking-wider text-metals-steel/55">
              Project / Shop Notes
            </p>
            <p className="mt-1 whitespace-pre-line text-sm text-metals-ink">{row.notes}</p>
          </div>
        ) : null}
      </div>

      {row.items?.length > 0 && (
        <div className="mt-6">
          <h2 className="font-display text-xl font-bold">
            Requested Items ({row.items.length})
          </h2>
          <ul className="mt-3 space-y-2">
            {row.items.map((it, idx) => (
              <li
                key={it.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-[4px] border border-metals-mist bg-white px-4 py-3 text-sm"
              >
                <div>
                  <p className="font-medium text-metals-ink">
                    <span className="mr-2 font-mono text-xs text-metals-red">
                      {String(idx + 1).padStart(2, '0')}
                    </span>
                    {it.description}
                  </p>
                  <p className="mt-0.5 text-xs text-metals-steel/65">
                    {[
                      it.gauge ? `Gauge: ${it.gauge}` : null,
                      it.colour ? `Colour: ${it.colour}` : null,
                    ]
                      .filter(Boolean)
                      .join(' · ') || 'Standard specification'}
                  </p>
                </div>
                <span className="rounded-[3px] border border-metals-mist bg-metals-fog px-2.5 py-1 font-mono text-xs font-semibold text-metals-ink">
                  Qty {it.quantity}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {row.files?.length > 0 && (
        <div className="mt-6">
          <h2 className="font-display text-xl font-bold">Attachments ({row.files.length})</h2>
          <ul className="mt-3 divide-y divide-metals-mist rounded-[4px] border border-metals-mist bg-white text-sm">
            {row.files.map((f) => {
              const busy = downloadingId === f.id;
              return (
                <li
                  key={f.id}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
                >
                  <span className="min-w-0 truncate text-metals-ink">
                    {f.original_name || f.id}
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleDownload(f.id, f.original_name)}
                    className="mk-btn-outline !h-9 shrink-0 !px-3 text-xs disabled:opacity-60"
                    aria-label={`Download ${f.original_name || 'file'}`}
                  >
                    {busy ? 'Downloading…' : 'Download'}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
