import { useState } from "react";
import { Check, ChevronDown, Copy, LogOut, Wallet } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { Menu, MenuItem, MenuPopup, MenuSeparator, MenuTrigger } from "@/components/ui/menu";

export function WalletMenu({ address, view, withdraw, disconnect, busy }: {
  address: string; view: () => void; withdraw: () => void; disconnect: () => Promise<void>; busy: boolean;
}) {
  const shortAddress = address.slice(0, 5) + "…" + address.slice(-4);
  const [message, setMessage] = useState("");
  const [disconnecting, setDisconnecting] = useState(false);
  async function copyAddress() {
    try {
      await navigator.clipboard.writeText(address);
      setMessage("Address copied");
    } catch {
      setMessage("Open View wallet to select and copy your address.");
    }
  }
  async function signOut() {
    setDisconnecting(true);
    setMessage("");
    try {
      await disconnect();
    } catch {
      setMessage("Couldn’t disconnect. Try again.");
    } finally {
      setDisconnecting(false);
    }
  }
  return (
    <Menu modal={false} onOpenChange={open => { if (open) setMessage(""); }}>
      <MenuTrigger className={buttonVariants({ variant: "ghost", className: "wallet-trigger" })} data-connected="true"
        aria-label={`Wallet options for ${shortAddress}`}>
        {shortAddress}<ChevronDown size={12} aria-hidden="true" />
      </MenuTrigger>
      <MenuPopup align="end" sideOffset={6} className="wallet-menu"
        portalProps={{ container: document.querySelector<HTMLElement>(".aevra-terminal") }}>
        <MenuItem closeOnClick={false} onClick={copyAddress} aria-label="Copy address">
          <span>{shortAddress}</span>
          {message === "Address copied" ? <Check /> : <Copy />}
        </MenuItem>
        <MenuSeparator />
        <MenuItem onClick={withdraw}>Withdraw</MenuItem>
        <MenuItem onClick={view}>View wallet <Wallet /></MenuItem>
        <MenuItem closeOnClick={false} disabled={busy || disconnecting} onClick={signOut}>
          {disconnecting ? "Disconnecting…" : "Disconnect"} <LogOut />
        </MenuItem>
        <p role="status">{message}</p>
      </MenuPopup>
    </Menu>
  );
}
