import styles from "./AdSlot.module.css";

// Footprint-only ad placeholder. AdSense is treated as a partial cost offset for
// this community utility (see claude.md §9), not a revenue play. Drop the real
// <ins class="adsbygoogle"> unit here once an account/slot exists; kept empty so
// the layout already reserves the space and nothing shifts when ads turn on.
export interface AdSlotProps {
  label?: string;
}

export function AdSlot({ label = "Advertisement" }: AdSlotProps) {
  return (
    <aside className={styles.slot} aria-hidden="true" data-ad-slot="reserved">
      <span className={styles.tag}>{label}</span>
    </aside>
  );
}
