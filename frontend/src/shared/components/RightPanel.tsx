import type { ReactNode } from "react";
import { createPortal } from "react-dom";

export function RightPanel({ children, label, onClose }: {
  children: ReactNode;
  label: string;
  onClose: () => void;
}) {
  return createPortal(
    <>
      <div className="panel-overlay fixed inset-0 z-40 bg-black/50" aria-hidden="true" onClick={onClose} />
      <aside
        className="right-panel fixed inset-y-0 right-0 z-50 w-full max-w-md overflow-y-auto border-l border-base-300 bg-base-100 text-base-content shadow-xl"
        role="dialog"
        aria-modal="true"
        aria-label={label}
      >
        {children}
      </aside>
    </>,
    document.body,
  );
}
