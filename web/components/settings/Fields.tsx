"use client";

import { useId, useState } from "react";
import { Occhio, OcchioBarrato } from "@/components/v3/Icone";
import { useSettings } from "./SettingsShell";

// Form pieces of the settings area: a button, a field with its label, hint and error, and the
// password field with its show/hide button. Colours and sizes come from the dashboard tokens.

type Variant = "primary" | "plain";

// Ink on light. In the dark theme the header's grey would be weaker than a plain button, so the
// filled one is bronze with night text (the accent's contrast, 5.9:1).
const PRIMARY =
  "border-hdr-bg bg-hdr-bg text-hdr-fg [:root[data-theme=dark]_&]:border-accent [:root[data-theme=dark]_&]:bg-accent [:root[data-theme=dark]_&]:text-bg ";

// A label may hold the name of a bank, so it wraps when there is no room.
// `aria-disabled` looks like `disabled` but keeps the focus and can be read: for a button that
// says when it will work again.
const buttonClass = (variant: Variant, className: string) =>
  "inline-flex min-h-[36px] max-w-full items-center justify-center break-words border px-4 py-1.5 text-center text-[12px] leading-snug tracking-[0.04em] disabled:cursor-not-allowed disabled:opacity-60 aria-disabled:cursor-not-allowed aria-disabled:opacity-60 mob:min-h-[44px] [@media(pointer:coarse)]:min-h-[44px] " +
  (variant === "primary" ? PRIMARY : "border-border bg-btn text-text hover:text-strong ") +
  className;

export function Button({
  variant = "plain",
  className = "",
  ...props
}: { variant?: Variant } & React.ComponentProps<"button">) {
  return <button type="button" {...props} className={buttonClass(variant, className)} />;
}

// A link that looks like a button: for going somewhere, not for doing something.
export function ButtonLink({
  variant = "plain",
  className = "",
  ...props
}: { variant?: Variant } & React.AnchorHTMLAttributes<HTMLAnchorElement>) {
  return <a {...props} className={buttonClass(variant, className)} />;
}

const INPUT =
  "h-10 min-w-0 flex-1 border border-input-border bg-input px-2.5 font-mono text-[13px] text-strong placeholder:text-text2 aria-[invalid=true]:border-neg mob:h-11 mob:text-[16px]";

interface FieldProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, "id"> {
  label: string;
  hint?: string;
  error?: string | null;
}

function Wrapper({ id, label, hint, error, children }: { id: string; label: string; hint?: string; error?: string | null; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-[12px] text-text">
        {label}
      </label>
      {children}
      {hint && (
        <p id={`${id}-hint`} className="font-sans text-[12px] text-text2">
          {hint}
        </p>
      )}
      {/* Always in the page, so that the reader of the screen announces what appears in it. */}
      <p id={`${id}-error`} role="alert" className="font-sans text-[12px] text-neg-text empty:hidden">
        {error ?? ""}
      </p>
    </div>
  );
}

const describedBy = (id: string, hint?: string, error?: string | null) =>
  [hint ? `${id}-hint` : null, error ? `${id}-error` : null].filter(Boolean).join(" ") || undefined;

export function TextField({ label, hint, error, ...input }: FieldProps) {
  const id = useId();
  return (
    <Wrapper id={id} label={label} hint={hint} error={error}>
      <input
        {...input}
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, hint, error)}
        className={INPUT.replace("flex-1", "w-full")}
      />
    </Wrapper>
  );
}

export function SelectField({
  label,
  hint,
  error,
  ...select
}: Pick<FieldProps, "label" | "hint" | "error"> & Omit<React.SelectHTMLAttributes<HTMLSelectElement>, "id">) {
  const id = useId();
  return (
    <Wrapper id={id} label={label} hint={hint} error={error}>
      <select
        {...select}
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, hint, error)}
        className={INPUT.replace("flex-1", "w-full")}
      />
    </Wrapper>
  );
}

// A yes/no choice: the whole line is the target. The label says what is on.
export function CheckField({
  label,
  hint,
  error,
  ...input
}: Omit<FieldProps, "type">) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="flex min-h-[26px] cursor-pointer items-start gap-3 py-0.5 text-text mob:min-h-[44px] [@media(pointer:coarse)]:min-h-[44px]">
        <input
          {...input}
          id={id}
          type="checkbox"
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, hint, error)}
          className="mt-0.5 h-[18px] w-[18px] shrink-0 accent-accent"
        />
        <span className="min-w-0 text-[13px]">{label}</span>
      </label>
      {hint && (
        <p id={`${id}-hint`} className="ml-[30px] font-sans text-[12px] text-text2">
          {hint}
        </p>
      )}
      <p id={`${id}-error`} role="alert" className="ml-[30px] font-sans text-[12px] text-neg-text empty:hidden">
        {error ?? ""}
      </p>
    </div>
  );
}

// The system's file chooser speaks the browser's language, so only its button and the name of the
// file are drawn here. The real input keeps the focus, the keyboard and the name.
export function FileField({
  label,
  hint,
  error,
  file,
  onFile,
  ...input
}: Omit<FieldProps, "onChange" | "value" | "type"> & { file: File | null; onFile: (file: File | null) => void }) {
  const id = useId();
  const { t } = useSettings();
  return (
    <Wrapper id={id} label={label} hint={hint} error={error}>
      <div className="relative flex min-w-0 items-center gap-3">
        <input
          {...input}
          id={id}
          type="file"
          onChange={(e) => onFile(e.target.files?.[0] ?? null)}
          aria-invalid={error ? true : undefined}
          aria-describedby={[`${id}-file`, describedBy(id, hint, error)].filter(Boolean).join(" ")}
          className="peer sr-only"
        />
        <label
          htmlFor={id}
          className={buttonClass("plain", "shrink-0 cursor-pointer text-[13px] tracking-normal peer-focus-visible:outline peer-focus-visible:outline-1 peer-focus-visible:outline-offset-1 peer-focus-visible:outline-accent")}
        >
          {t("file.pick")}
        </label>
        <span id={`${id}-file`} className="min-w-0 break-all font-sans text-[13px] text-text2">
          {file ? file.name : t("file.none")}
        </span>
      </div>
    </Wrapper>
  );
}

export function PasswordField({ label, hint, error, showLabel, ...input }: FieldProps & { showLabel?: string }) {
  const id = useId();
  const { t } = useSettings();
  const [shown, setShown] = useState(false);
  return (
    <Wrapper id={id} label={label} hint={hint} error={error}>
      <div className="flex">
        <input
          {...input}
          id={id}
          type={shown ? "text" : "password"}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, hint, error)}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className={INPUT}
        />
        <button
          type="button"
          aria-pressed={shown}
          aria-controls={id}
          aria-label={showLabel ?? t("password.show")}
          title={showLabel ?? t("password.show")}
          onClick={() => setShown((v) => !v)}
          className={
            "flex h-10 w-11 shrink-0 items-center justify-center border border-l-0 border-input-border mob:h-11 mob:w-12 " +
            (shown ? "bg-hdr-bg text-hdr-fg" : "bg-btn text-text hover:text-strong")
          }
        >
          {shown ? <OcchioBarrato /> : <Occhio />}
        </button>
      </div>
    </Wrapper>
  );
}
