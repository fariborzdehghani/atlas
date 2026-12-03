"use client";
import { ReactNode, useState } from "react";
import * as Select from "@radix-ui/react-select";
import * as Alert from "@radix-ui/react-alert-dialog";
import {
  Check,
  ChevronDown,
  ArrowRight,
  FolderSearch,
  LoaderCircle,
  Moon,
  Sun,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useApp } from "./context";
import { apiResource } from "./api";
export function Brand({ small = false }: { small?: boolean }) {
  const { branding, brandingReady } = useApp();
  const [failedLogo, setFailedLogo] = useState("");
  const customLogo = Boolean(
    branding.logo_url && failedLogo !== branding.logo_url,
  );
  const pendingLogo = !brandingReady && !customLogo;
  return (
    <span className={"brand " + (small ? "brand-small" : "")}>
      <span
        className={
          "brand-symbol" +
          (customLogo
            ? " brand-symbol-custom"
            : pendingLogo
              ? " brand-symbol-pending"
              : " brand-symbol-default")
        }
      >
        {customLogo ? (
          <img
            src={apiResource(branding.logo_url)}
            alt={branding.name}
            onError={() => setFailedLogo(branding.logo_url)}
          />
        ) : !pendingLogo ? (
          <svg viewBox="0 0 64 64" fill="currentColor" aria-hidden="true">
            {/* A hexagonal cell with a Z cut through its center. */}
            <path
              fillRule="evenodd"
              clipRule="evenodd"
              d="M29 4.73Q32 3 35 4.73L55 16.27Q58 18 58 21.46V42.54Q58 46 55 47.73L35 59.27Q32 61 29 59.27L9 47.73Q6 46 6 42.54V21.46Q6 18 9 16.27ZM18 20V27H35L18 37V44H46V37H29L46 27V20Z"
            />
          </svg>
        ) : null}
      </span>
      {!small && (
        <span>
          {branding.name}
          <span className="brand-sub">{branding.tagline}</span>
        </span>
      )}
    </span>
  );
}
export function Spinner({ size = 20 }: { size?: number }) {
  return (
    <svg className="spin" width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <g className="spinner-ring">
        <LoaderCircle size={24} style={{ color: "inherit" }} />
        <animateTransform
          attributeName="transform"
          type="rotate"
          from="0 12 12"
          to="360 12 12"
          dur="900ms"
          repeatCount="indefinite"
        />
      </g>
    </svg>
  );
}
export function SelectField({
  value,
  onChange,
  options,
  placeholder = "انتخاب کنید",
  label,
  disabled = false,
  allowEmpty = true,
}: {
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string }[];
  placeholder?: string;
  label?: string;
  disabled?: boolean;
  allowEmpty?: boolean;
}) {
  return (
    <Select.Root
      disabled={disabled}
      value={value || "__none"}
      onValueChange={(v) => onChange(v === "__none" ? "" : v)}
      dir="rtl"
    >
      <Select.Trigger
        className="select-trigger"
        aria-label={label || placeholder}
      >
        <Select.Value placeholder={placeholder} />
        <Select.Icon>
          <ChevronDown size={16} />
        </Select.Icon>
      </Select.Trigger>
      <Select.Portal>
        <Select.Content
          position="popper"
          sideOffset={6}
          className="select-content"
        >
          <Select.Viewport>
            {allowEmpty && (
              <Select.Item value="__none" className="select-item">
                <Select.ItemText>{placeholder}</Select.ItemText>
                <Select.ItemIndicator>
                  <Check size={15} />
                </Select.ItemIndicator>
              </Select.Item>
            )}
            {options
              .filter((o) => o.value)
              .map((o) => (
                <Select.Item
                  key={o.value}
                  value={o.value}
                  className="select-item"
                >
                  <Select.ItemText>{o.label}</Select.ItemText>
                  <Select.ItemIndicator>
                    <Check size={15} />
                  </Select.ItemIndicator>
                </Select.Item>
              ))}
          </Select.Viewport>
        </Select.Content>
      </Select.Portal>
    </Select.Root>
  );
}
export function Toggle({
  checked,
  onChange,
  label,
  disabled = false,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      className={"toggle " + (checked ? "on" : "")}
      onClick={() => onChange(!checked)}
    >
      <span />
    </button>
  );
}
export function Confirm({
  children,
  title,
  description,
  onConfirm,
  open,
  onOpenChange,
  onCloseAutoFocus,
}: {
  children?: ReactNode;
  title: string;
  description: string;
  onConfirm: () => void;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  onCloseAutoFocus?: (event: Event) => void;
}) {
  return (
    <Alert.Root open={open} onOpenChange={onOpenChange}>
      {children && <Alert.Trigger asChild>{children}</Alert.Trigger>}
      <Alert.Portal>
        <Alert.Overlay className="dialog-overlay" />
        <Alert.Content
          className="dialog"
          dir="rtl"
          onCloseAutoFocus={onCloseAutoFocus}
        >
          <Alert.Title>{title}</Alert.Title>
          <Alert.Description>{description}</Alert.Description>
          <div className="actions">
            <Alert.Cancel className="button secondary">انصراف</Alert.Cancel>
            <Alert.Action className="button danger" onClick={onConfirm}>
              تأیید و ادامه
            </Alert.Action>
          </div>
        </Alert.Content>
      </Alert.Portal>
    </Alert.Root>
  );
}
export function ThemeToggle() {
  const app = useApp();
  return (
    <button
      type="button"
      className="icon-button theme-toggle"
      aria-label={
        app.theme === "light" ? "فعال کردن حالت تیره" : "فعال کردن حالت روشن"
      }
      title={app.theme === "light" ? "حالت تیره" : "حالت روشن"}
      onClick={app.toggleTheme}
    >
      {app.theme === "light" ? <Moon size={19} /> : <Sun size={19} />}
    </button>
  );
}
export function PageHead({
  title,
  description,
  action,
  back,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  back?: string;
}) {
  const path = usePathname();
  const { user } = useApp();
  const inSettings =
    path.startsWith("/admin") ||
    (user?.role === "admin" && path.startsWith("/knowledge"));
  return (
    <header className="page-heading">
      <div>
        {back && (
          <Link className="back-link" href={back}>
            <ArrowRight size={16} />
            بازگشت
          </Link>
        )}
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {inSettings ? (
        action
      ) : (
        <div className="page-heading-actions">
          {action}
          <ThemeToggle />
        </div>
      )}
    </header>
  );
}
export function Empty({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <span className="empty-icon">
        <FolderSearch size={27} />
      </span>
      <h2>{title}</h2>
      <p>{description}</p>
      {action}
    </div>
  );
}
export function ErrorBox({ message }: { message: string }) {
  return message ? (
    <div className="error-box" role="alert">
      {message}
    </div>
  ) : null;
}
export function Skeleton({
  variant = "page",
}: {
  variant?: "page" | "list" | "chat" | "reply";
}) {
  const widths =
    variant === "chat"
      ? ["38%", "84%", "74%", "52%"]
      : variant === "reply"
        ? ["90%", "76%", "48%"]
        : variant === "list"
          ? ["100%", "100%", "100%", "100%"]
          : ["min(220px, 70%)", "55%", "100%"];
  return (
    <div
      className={`loading-skeleton loading-skeleton-${variant}`}
      role="status"
      aria-label="در حال بارگذاری"
    >
      {widths.map((width, index) => (
        <div
          key={index}
          className="skeleton"
          style={{ width }}
          aria-hidden="true"
        />
      ))}
    </div>
  );
}
