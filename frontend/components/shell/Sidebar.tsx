import { Link } from "@/i18n/navigation";
import type { NavItem } from "@/lib/nav";

type Props = { items: NavItem[]; label: string };

export function Sidebar({ items, label }: Props) {
  return (
    <nav aria-label={label} className="w-60 shrink-0 bg-ink py-4 text-white">
      <ul className="flex flex-col gap-1">
        {items.map((item) => (
          <li key={item.key}>
            <Link
              href={item.href}
              aria-current={item.active ? "page" : undefined}
              className={`flex items-center justify-between border-s-[3px] px-4 py-2.5 text-sm hover:bg-white/10 ${
                item.active
                  ? "border-s-lapis bg-white/10 font-medium"
                  : "border-s-transparent text-white/80"
              }`}
            >
              <span>{item.label}</span>
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}
