import { useId, useRef, useState } from 'react';
import { FileText, Paperclip, Trash2, UploadCloud } from 'lucide-react';

export const ALLOWED_EXTENSIONS = ['.pdf', '.jpg', '.jpeg', '.png', '.dwg', '.dxf'] as const;
export const ACCEPT_ATTRIBUTE = '.pdf,.jpg,.jpeg,.png,.dwg,.dxf';
export const MAX_UPLOAD_FILES = 10;
export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024; // 25 MB

type Props = {
  files: File[];
  onChange: (next: File[]) => void;
  maxFiles?: number;
  maxBytes?: number;
  disabled?: boolean;
  label?: string;
  helperText?: string;
};

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  return `${(kb / 1024).toFixed(1)} MB`;
}

function hasAllowedExtension(name: string): boolean {
  const lower = (name || '').toLowerCase();
  return ALLOWED_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

export default function FileUploadZone({
  files,
  onChange,
  maxFiles = MAX_UPLOAD_FILES,
  maxBytes = MAX_UPLOAD_BYTES,
  disabled = false,
  label = 'Upload drawings, cut lists, or site photos',
  helperText = 'PDF, JPG, PNG, DWG, or DXF — up to 10 files, 25 MB each',
}: Props) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);

  const addIncomingFiles = (incoming: FileList | File[]) => {
    if (disabled) return;
    const list = Array.from(incoming || []);
    if (!list.length) return;

    const errors: string[] = [];
    const accepted: File[] = [...files];

    for (const file of list) {
      if (!hasAllowedExtension(file.name)) {
        errors.push(`"${file.name}" is not a supported file type.`);
        continue;
      }
      if (file.size > maxBytes) {
        errors.push(`"${file.name}" exceeds the ${Math.round(maxBytes / (1024 * 1024))} MB limit.`);
        continue;
      }
      if (accepted.length >= maxFiles) {
        errors.push(`Maximum of ${maxFiles} files allowed.`);
        break;
      }
      // Avoid exact duplicate file name + size + lastModified
      const isDup = accepted.some(
        (existing) =>
          existing.name === file.name &&
          existing.size === file.size &&
          existing.lastModified === file.lastModified,
      );
      if (!isDup) {
        accepted.push(file);
      }
    }

    setValidationError(errors.length ? errors.join(' ') : null);
    onChange(accepted);
  };

  const removeAt = (index: number) => {
    if (disabled) return;
    setValidationError(null);
    onChange(files.filter((_, i) => i !== index));
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setDragging(false);
    if (disabled) return;
    if (e.dataTransfer?.files?.length) {
      addIncomingFiles(e.dataTransfer.files);
    }
  };

  const remaining = Math.max(0, maxFiles - files.length);

  return (
    <div className="space-y-3">
      <div
        role="button"
        tabIndex={disabled ? -1 : 0}
        aria-disabled={disabled}
        aria-label={label}
        onClick={() => !disabled && inputRef.current?.click()}
        onKeyDown={(e) => {
          if (disabled) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragEnter={(e) => {
          e.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={(e) => {
          e.preventDefault();
          if (e.currentTarget === e.target) setDragging(false);
        }}
        onDrop={handleDrop}
        className={`group relative rounded-[4px] border border-dashed px-5 py-7 text-center transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-metals-red/40 motion-reduce:transition-none ${
          disabled
            ? 'cursor-not-allowed border-metals-mist bg-metals-fog/60 opacity-60'
            : dragging
              ? 'cursor-copy border-metals-red bg-metals-red/[0.04]'
              : 'cursor-pointer border-metals-steel/30 bg-metals-fog/40 hover:border-metals-red/60 hover:bg-metals-fog/80'
        }`}
      >
        <input
          id={inputId}
          ref={inputRef}
          type="file"
          multiple
          disabled={disabled}
          accept={ACCEPT_ATTRIBUTE}
          className="sr-only"
          onChange={(e) => {
            if (e.target.files) {
              addIncomingFiles(e.target.files);
              e.target.value = '';
            }
          }}
        />
        <div className="mx-auto flex max-w-md flex-col items-center gap-2">
          <span
            className={`inline-flex h-10 w-10 items-center justify-center rounded-[4px] border transition-colors motion-reduce:transition-none ${
              dragging
                ? 'border-metals-red bg-metals-red text-white'
                : 'border-metals-mist bg-white text-metals-ink group-hover:border-metals-red/40 group-hover:text-metals-red'
            }`}
          >
            <UploadCloud className="h-5 w-5" aria-hidden />
          </span>
          <p className="text-sm font-semibold text-metals-ink">
            {dragging ? 'Drop files to attach' : label}
          </p>
          <p className="text-xs text-metals-steel/80">
            Drag and drop files here, or{' '}
            <span className="font-semibold text-metals-red underline-offset-2 group-hover:underline">
              browse from device
            </span>
          </p>
          <p className="text-[11px] text-metals-steel/65">
            {helperText}
            {files.length > 0 ? ` · ${files.length}/${maxFiles} attached` : ''}
            {remaining === 0 ? ' (limit reached)' : ''}
          </p>
        </div>
      </div>

      {validationError ? (
        <div
          role="alert"
          className="rounded-[4px] border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-medium text-red-700"
        >
          {validationError}
        </div>
      ) : null}

      {files.length > 0 ? (
        <ul className="divide-y divide-metals-mist rounded-[4px] border border-metals-mist bg-white">
          {files.map((file, idx) => (
            <li
              key={`${file.name}-${file.size}-${file.lastModified}-${idx}`}
              className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-sm"
            >
              <div className="flex min-w-0 items-center gap-2.5">
                {file.name.toLowerCase().endsWith('.pdf') ? (
                  <FileText className="h-4 w-4 shrink-0 text-metals-red" aria-hidden />
                ) : (
                  <Paperclip className="h-4 w-4 shrink-0 text-metals-steel/70" aria-hidden />
                )}
                <div className="min-w-0">
                  <p className="truncate font-medium text-metals-ink">{file.name}</p>
                  <p className="text-[11px] text-metals-steel/70">{formatFileSize(file.size)}</p>
                </div>
              </div>
              <button
                type="button"
                disabled={disabled}
                onClick={() => removeAt(idx)}
                aria-label={`Remove ${file.name}`}
                className="inline-flex shrink-0 items-center gap-1 rounded-[4px] border border-metals-mist px-2.5 py-1 text-xs font-medium text-metals-steel transition-colors hover:border-red-300 hover:bg-red-50 hover:text-red-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-metals-red/40 disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden />
                <span>Remove</span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
