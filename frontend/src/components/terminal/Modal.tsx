import { useState, type ReactNode } from "react";
import { Dialog, DialogPopup, DialogTitle } from "@/components/ui/dialog";

export function Modal({
  title,
  close,
  children,
  sheet = false,
  walletPicker = false,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
  sheet?: boolean;
  walletPicker?: boolean;
}) {
  const [opener] = useState(() => document.activeElement as HTMLElement | null);
  return (
    <Dialog
      defaultOpen
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogPopup
        className={walletPicker ? "desk-modal wallet-popup" : sheet ? "desk-modal sheet" : "desk-modal"}
        portalProps={{
          container: document.querySelector<HTMLElement>(".aevra-terminal"),
        }}
        closeProps={{ "aria-label": "Close dialog" }}
        bottomStickOnMobile={sheet}
        finalFocus={opener ? () => opener : undefined}
      >
        <section>
          <DialogTitle>{title}</DialogTitle>
          {children}
        </section>
      </DialogPopup>
    </Dialog>
  );
}
