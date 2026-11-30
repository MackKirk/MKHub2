import { FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { Check, CheckCircle2, PackageCheck, Plus, Trash2, Truck } from 'lucide-react';
import toast from 'react-hot-toast';
import FileUploadZone from '@/components/FileUploadZone';
import MkCheckbox from '@/components/MkCheckbox';
import PageHeader from '@/components/PageHeader';
import SectionReveal from '@/components/SectionReveal';
import { usePortalPrefill } from '@/hooks/usePortalPrefill';
import { ApiError, apiForm } from '@/lib/api';

const MAX_ORDER_ITEMS = 30;

type LineItem = {
  description: string;
  gauge: string;
  colour: string;
  quantity: number;
  catalog_product_id?: string;
};

type OrderResponse = {
  id: string;
  submission_code: string;
  confirmation_email_status?: 'queued' | 'skipped' | 'sent' | 'failed';
};

export default function Orders() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { isAuthenticated, profile } = usePortalPrefill();

  const [contactName, setContactName] = useState('');
  const [companyName, setCompanyName] = useState('');
  const [projectPo, setProjectPo] = useState('');
  const [contactEmail, setContactEmail] = useState('');
  const [contactPhone, setContactPhone] = useState('');
  const [delivery, setDelivery] = useState<'pickup' | 'delivery'>('pickup');
  const [deliveryAddress, setDeliveryAddress] = useState('');
  const [notes, setNotes] = useState('');
  const [notifyEmail, setNotifyEmail] = useState(true);
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const [items, setItems] = useState<LineItem[]>(() => {
    const name = params.get('name');
    const productId = params.get('product_id') || undefined;
    if (name) {
      return [
        {
          description: name,
          gauge: '',
          colour: '',
          quantity: 1,
          catalog_product_id: productId,
        },
      ];
    }
    return [{ description: '', gauge: '', colour: '', quantity: 1 }];
  });

  const dirtyRef = useRef({
    contactName: false,
    companyName: false,
    contactEmail: false,
    contactPhone: false,
  });

  useEffect(() => {
    if (!profile) return;
    const profileName = profile.name || profile.full_name || '';
    if (!dirtyRef.current.contactName && profileName) {
      setContactName((prev) => prev || profileName);
    }
    if (!dirtyRef.current.contactEmail && profile.email) {
      setContactEmail((prev) => prev || profile.email || '');
    }
    if (!dirtyRef.current.companyName && profile.company_name) {
      setCompanyName((prev) => prev || profile.company_name || '');
    }
    if (!dirtyRef.current.contactPhone && profile.phone) {
      setContactPhone((prev) => prev || profile.phone || '');
    }
  }, [profile]);

  const validItemCount = useMemo(
    () => items.filter((i) => i.description.trim().length > 0).length,
    [items],
  );

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;

    setFormError(null);
    if (!contactName.trim()) {
      setFormError('Please enter your name.');
      return;
    }
    if (!contactEmail.trim()) {
      setFormError('Please enter a valid email address.');
      return;
    }
    if (!contactPhone.trim()) {
      setFormError('Please enter a phone number.');
      return;
    }
    if (validItemCount === 0) {
      setFormError('Please add a description for at least one order item.');
      return;
    }
    if (delivery === 'delivery' && !deliveryAddress.trim()) {
      setFormError('Please enter a delivery address or switch to Shop Pickup.');
      return;
    }

    const fd = new FormData();
    fd.set('contact_name', contactName.trim());
    fd.set('company_name', companyName.trim());
    fd.set('project_po', projectPo.trim());
    fd.set('contact_email', contactEmail.trim());
    fd.set('contact_phone', contactPhone.trim());
    fd.set('delivery_method', delivery);
    if (delivery === 'delivery') {
      fd.set('delivery_address', deliveryAddress.trim());
    }
    fd.set('notes', notes.trim());
    fd.set('notify_email', notifyEmail ? 'true' : 'false');
    // SMS notifications are not active; preserve field for backend compatibility
    fd.set('notify_sms', 'false');

    fd.set(
      'items_json',
      JSON.stringify(
        items
          .filter((i) => i.description.trim())
          .map((i) => ({
            description: i.description.trim(),
            gauge: i.gauge.trim() || undefined,
            colour: i.colour.trim() || undefined,
            quantity: Math.max(1, Number(i.quantity) || 1),
            catalog_product_id: i.catalog_product_id || undefined,
          })),
      ),
    );
    files.forEach((f) => fd.append('files', f));

    setBusy(true);
    try {
      const res = await apiForm<OrderResponse>('/public/metals/orders', fd);
      toast.success('Order request submitted');
      navigate(
        `/submit-success?code=${encodeURIComponent(res.submission_code)}&kind=order`,
        {
          state: {
            code: res.submission_code,
            kind: 'order',
            emailStatus: res.confirmation_email_status,
          },
        },
      );
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Unable to submit your order request. Please try again.';
      setFormError(msg);
      toast.error(msg);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="bg-metals-fog/40">
      <PageHeader
        container="wide"
        eyebrow="Custom order request"
        title="Place a custom order"
        description={
          <>
            Submit your order details for review and confirmation by our team. Need pricing first?{' '}
            <Link to="/quote" className="font-semibold text-metals-red underline-offset-2 hover:underline">
              Request a free estimate
            </Link>
            .
          </>
        }
      />

      <div className="mk-container-wide py-10 md:py-12">
        <form
          onSubmit={onSubmit}
          noValidate
          className="rounded-[4px] border border-metals-mist bg-white p-6 shadow-sm sm:p-8"
        >
          {isAuthenticated && profile ? (
            <div className="mb-6 flex items-center gap-2.5 rounded-[4px] border border-metals-mist bg-metals-fog/60 px-4 py-2.5 text-xs text-metals-steel">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-metals-red" aria-hidden />
              <span>
                Signed in as <strong className="text-metals-ink">{profile.email}</strong>. This
                order request will be linked to your Customer Portal.
              </span>
            </div>
          ) : null}

          {formError ? (
            <div
              role="alert"
              className="mb-6 rounded-[4px] border border-red-200 bg-red-50 px-4 py-3 text-sm font-medium text-red-700"
            >
              {formError}
            </div>
          ) : null}

          {/* 01 — Contact Details */}
          <SectionReveal>
            <section aria-labelledby="order-sec-01" className="pb-8">
              <div className="mb-5 flex items-baseline gap-3 border-b border-metals-mist pb-3">
                <span className="font-mono text-xs font-bold tracking-widest text-metals-red">
                  01
                </span>
                <h2 id="order-sec-01" className="text-base font-bold tracking-tight text-metals-ink">
                  Contact Details
                </h2>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <label className="block text-sm sm:col-span-2">
                  <span className="font-medium text-metals-ink">
                    Full Name <span className="text-metals-red">*</span>
                  </span>
                  <input
                    name="contact_name"
                    type="text"
                    required
                    autoComplete="name"
                    value={contactName}
                    onChange={(e) => {
                      dirtyRef.current.contactName = true;
                      setContactName(e.target.value);
                    }}
                    placeholder="Jane Smith"
                    className="mk-input mt-1.5"
                  />
                </label>

                <label className="block text-sm">
                  <span className="font-medium text-metals-ink">Business Name</span>
                  <input
                    name="company_name"
                    type="text"
                    autoComplete="organization"
                    value={companyName}
                    onChange={(e) => {
                      dirtyRef.current.companyName = true;
                      setCompanyName(e.target.value);
                    }}
                    placeholder="Optional"
                    className="mk-input mt-1.5"
                  />
                </label>

                <label className="block text-sm">
                  <span className="font-medium text-metals-ink">Project / PO</span>
                  <input
                    name="project_po"
                    type="text"
                    value={projectPo}
                    onChange={(e) => setProjectPo(e.target.value)}
                    placeholder="Job name or PO number"
                    className="mk-input mt-1.5"
                  />
                </label>

                <label className="block text-sm">
                  <span className="font-medium text-metals-ink">
                    Email <span className="text-metals-red">*</span>
                  </span>
                  <input
                    name="contact_email"
                    type="email"
                    required
                    autoComplete="email"
                    value={contactEmail}
                    onChange={(e) => {
                      dirtyRef.current.contactEmail = true;
                      setContactEmail(e.target.value);
                    }}
                    placeholder="jane@company.com"
                    className="mk-input mt-1.5"
                  />
                </label>

                <label className="block text-sm">
                  <span className="font-medium text-metals-ink">
                    Phone <span className="text-metals-red">*</span>
                  </span>
                  <input
                    name="contact_phone"
                    type="tel"
                    required
                    autoComplete="tel"
                    value={contactPhone}
                    onChange={(e) => {
                      dirtyRef.current.contactPhone = true;
                      setContactPhone(e.target.value);
                    }}
                    placeholder="(604) 555-0140"
                    className="mk-input mt-1.5"
                  />
                </label>
              </div>

              <div className="mt-5 rounded-[4px] border border-metals-mist bg-metals-fog/40 px-4 py-3">
                <MkCheckbox
                  name="notify_email"
                  value="true"
                  checked={notifyEmail}
                  onChange={setNotifyEmail}
                  label="Send me email updates when my order request status changes"
                />
              </div>
            </section>
          </SectionReveal>

          {/* 02 — Order Items */}
          <SectionReveal delay={1}>
            <section aria-labelledby="order-sec-02" className="border-t border-metals-mist py-8">
              <div className="mb-5 flex flex-wrap items-center justify-between gap-3 border-b border-metals-mist pb-3">
                <div className="flex items-baseline gap-3">
                  <span className="font-mono text-xs font-bold tracking-widest text-metals-red">
                    02
                  </span>
                  <h2 id="order-sec-02" className="text-base font-bold tracking-tight text-metals-ink">
                    Order Items
                  </h2>
                  <span className="text-xs text-metals-steel/70">
                    ({items.length}/{MAX_ORDER_ITEMS})
                  </span>
                </div>
                <button
                  type="button"
                  disabled={busy || items.length >= MAX_ORDER_ITEMS}
                  onClick={() =>
                    setItems((prev) =>
                      prev.length < MAX_ORDER_ITEMS
                        ? [...prev, { description: '', gauge: '', colour: '', quantity: 1 }]
                        : prev,
                    )
                  }
                  className="inline-flex items-center gap-1.5 rounded-[4px] border border-metals-red/30 bg-metals-red/[0.04] px-3 py-1.5 text-xs font-semibold uppercase tracking-wider text-metals-red transition-colors hover:bg-metals-red hover:text-white disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden />
                  <span>Add item</span>
                </button>
              </div>

              <div className="space-y-4">
                {items.map((item, idx) => (
                  <div
                    key={idx}
                    className="rounded-[4px] border border-metals-mist bg-metals-fog/30 p-4 sm:p-5"
                  >
                    <div className="mb-3 flex items-center justify-between gap-2">
                      <p className="font-mono text-xs font-bold uppercase tracking-wider text-metals-red">
                        Item {String(idx + 1).padStart(2, '0')}
                      </p>
                      {items.length > 1 ? (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => setItems((prev) => prev.filter((_, i) => i !== idx))}
                          className="inline-flex items-center gap-1 rounded-[4px] px-2 py-1 text-xs font-medium text-metals-steel transition-colors hover:bg-red-50 hover:text-red-700"
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden />
                          <span>Remove</span>
                        </button>
                      ) : null}
                    </div>

                    <div className="grid gap-3 sm:grid-cols-12">
                      <label className="block text-sm sm:col-span-6">
                        <span className="text-xs font-medium text-metals-steel">
                          Profile / Description <span className="text-metals-red">*</span>
                        </span>
                        <input
                          value={item.description}
                          onChange={(e) => {
                            const v = e.target.value;
                            setItems((prev) =>
                              prev.map((it, i) => (i === idx ? { ...it, description: v } : it)),
                            );
                          }}
                          placeholder="e.g. J-Trim / Drip Edge, 10 ft"
                          className="mk-input mt-1 bg-white"
                        />
                      </label>

                      <label className="block text-sm sm:col-span-2">
                        <span className="text-xs font-medium text-metals-steel">Gauge</span>
                        <input
                          value={item.gauge}
                          onChange={(e) => {
                            const v = e.target.value;
                            setItems((prev) =>
                              prev.map((it, i) => (i === idx ? { ...it, gauge: v } : it)),
                            );
                          }}
                          placeholder="24ga"
                          className="mk-input mt-1 bg-white"
                        />
                      </label>

                      <label className="block text-sm sm:col-span-2">
                        <span className="text-xs font-medium text-metals-steel">Colour</span>
                        <input
                          value={item.colour}
                          onChange={(e) => {
                            const v = e.target.value;
                            setItems((prev) =>
                              prev.map((it, i) => (i === idx ? { ...it, colour: v } : it)),
                            );
                          }}
                          placeholder="Charcoal"
                          className="mk-input mt-1 bg-white"
                        />
                      </label>

                      <label className="block text-sm sm:col-span-2">
                        <span className="text-xs font-medium text-metals-steel">Qty</span>
                        <input
                          type="number"
                          min={1}
                          value={item.quantity}
                          onChange={(e) => {
                            const v = Math.max(1, Number(e.target.value) || 1);
                            setItems((prev) =>
                              prev.map((it, i) => (i === idx ? { ...it, quantity: v } : it)),
                            );
                          }}
                          className="mk-input mt-1 bg-white"
                        />
                      </label>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </SectionReveal>

          {/* 03 — Pickup or Delivery & Notes */}
          <SectionReveal delay={2}>
            <section aria-labelledby="order-sec-03" className="border-t border-metals-mist py-8">
              <div className="mb-5 flex items-baseline gap-3 border-b border-metals-mist pb-3">
                <span className="font-mono text-xs font-bold tracking-widest text-metals-red">
                  03
                </span>
                <h2 id="order-sec-03" className="text-base font-bold tracking-tight text-metals-ink">
                  Pickup or Delivery &amp; Notes
                </h2>
              </div>

              <div
                role="radiogroup"
                aria-label="Fulfillment preference"
                className="grid gap-3 sm:grid-cols-2"
              >
                <button
                  type="button"
                  role="radio"
                  aria-checked={delivery === 'pickup'}
                  onClick={() => setDelivery('pickup')}
                  className={`flex items-start gap-3 rounded-[4px] border p-4 text-left transition-colors motion-reduce:transition-none ${
                    delivery === 'pickup'
                      ? 'border-metals-red bg-metals-red/[0.04]'
                      : 'border-metals-mist bg-white hover:border-metals-steel/40 hover:bg-metals-fog/40'
                  }`}
                >
                  <span
                    className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[4px] border ${
                      delivery === 'pickup'
                        ? 'border-metals-red bg-metals-red text-white'
                        : 'border-metals-mist bg-metals-fog/60 text-metals-steel'
                    }`}
                  >
                    <PackageCheck className="h-4 w-4" aria-hidden />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-metals-ink">Shop Pickup</span>
                      {delivery === 'pickup' ? (
                        <Check className="h-4 w-4 text-metals-red" aria-hidden />
                      ) : null}
                    </span>
                    <span className="mt-0.5 block text-xs text-metals-steel/80">
                      Pick up directly from our fabrication shop once confirmed ready.
                    </span>
                  </span>
                </button>

                <button
                  type="button"
                  role="radio"
                  aria-checked={delivery === 'delivery'}
                  onClick={() => setDelivery('delivery')}
                  className={`flex items-start gap-3 rounded-[4px] border p-4 text-left transition-colors motion-reduce:transition-none ${
                    delivery === 'delivery'
                      ? 'border-metals-red bg-metals-red/[0.04]'
                      : 'border-metals-mist bg-white hover:border-metals-steel/40 hover:bg-metals-fog/40'
                  }`}
                >
                  <span
                    className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[4px] border ${
                      delivery === 'delivery'
                        ? 'border-metals-red bg-metals-red text-white'
                        : 'border-metals-mist bg-metals-fog/60 text-metals-steel'
                    }`}
                  >
                    <Truck className="h-4 w-4" aria-hidden />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-metals-ink">Delivery</span>
                      {delivery === 'delivery' ? (
                        <Check className="h-4 w-4 text-metals-red" aria-hidden />
                      ) : null}
                    </span>
                    <span className="mt-0.5 block text-xs text-metals-steel/80">
                      Coordinate jobsite or warehouse delivery with our team.
                    </span>
                  </span>
                </button>
              </div>

              {delivery === 'delivery' ? (
                <label className="mt-4 block text-sm">
                  <span className="font-medium text-metals-ink">
                    Delivery Address <span className="text-metals-red">*</span>
                  </span>
                  <textarea
                    name="delivery_address"
                    rows={2}
                    required
                    value={deliveryAddress}
                    onChange={(e) => setDeliveryAddress(e.target.value)}
                    placeholder="Street address, city, site contact or receiving instructions"
                    className="mk-input mt-1.5"
                  />
                </label>
              ) : null}

              <label className="mt-5 block text-sm">
                <span className="font-medium text-metals-ink">Comments / Shop Notes</span>
                <textarea
                  name="notes"
                  rows={3}
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Anything our fabrication shop should know (hem sides, protective film, timing)…"
                  className="mk-input mt-1.5"
                />
              </label>
            </section>
          </SectionReveal>

          {/* 04 — Attachments */}
          <SectionReveal delay={3}>
            <section aria-labelledby="order-sec-04" className="border-t border-metals-mist pt-8">
              <div className="mb-5 flex items-baseline gap-3 border-b border-metals-mist pb-3">
                <span className="font-mono text-xs font-bold tracking-widest text-metals-red">
                  04
                </span>
                <h2 id="order-sec-04" className="text-base font-bold tracking-tight text-metals-ink">
                  Attachments
                </h2>
                <span className="text-xs text-metals-steel/70">(Optional)</span>
              </div>

              <FileUploadZone
                files={files}
                onChange={setFiles}
                disabled={busy}
                label="Upload profile drawings, cut lists, or sketches"
              />
            </section>
          </SectionReveal>

          {/* Submit Bar */}
          <div className="mt-8 flex flex-col gap-4 border-t border-metals-mist pt-6 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1">
              <button
                type="submit"
                disabled={busy || validItemCount === 0}
                className="mk-btn-primary w-full justify-center px-7 py-3 text-sm font-semibold sm:w-auto disabled:opacity-60"
              >
                {busy ? 'Submitting order request…' : 'Submit order request'}
              </button>
              <p className="text-xs text-metals-steel/70">
                No payment is collected online. Our team reviews and confirms every custom order.
              </p>
            </div>

            {!isAuthenticated ? (
              <p className="text-xs text-metals-steel/80">
                Already a customer?{' '}
                <Link to="/login" className="font-semibold text-metals-red hover:underline">
                  Sign in
                </Link>{' '}
                to track this request in your portal.
              </p>
            ) : (
              <p className="text-xs text-metals-steel/80">
                Track status anytime in{' '}
                <Link to="/account" className="font-semibold text-metals-red hover:underline">
                  Customer Portal
                </Link>
                .
              </p>
            )}
          </div>
        </form>
      </div>
    </div>
  );
}
