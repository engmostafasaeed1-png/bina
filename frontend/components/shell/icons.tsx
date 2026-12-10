import {
  ArrowLeftRight,
  Blocks,
  BookOpen,
  Building2,
  CalendarDays,
  Circle,
  Clock,
  Coins,
  Cog,
  FileText,
  LayoutDashboard,
  LayoutGrid,
  Mail,
  Scale,
  Settings,
  Shield,
  Sparkles,
  TrendingUp,
  Upload,
  Vault,
  type LucideIcon,
} from "lucide-react";

/** The lucide icon of each name `lib/nav.ts` emits. */
const ICONS: Record<string, LucideIcon> = {
  grid: LayoutGrid,
  blocks: Blocks,
  building: Building2,
  clock: Clock,
  file: FileText,
  sparkles: Sparkles,
  shield: Shield,
  settings: Settings,
  layout: LayoutDashboard,
  calendar: CalendarDays,
  coins: Coins,
  swap: ArrowLeftRight,
  mail: Mail,
  book: BookOpen,
  upload: Upload,
  gear: Cog,
  scale: Scale,
  vault: Vault,
  "trending-up": TrendingUp,
};

/** A menu icon by name; an unknown name gets a plain circle. Decorative: the label names it. */
export function NavIcon({ name, className }: { name: string; className?: string }) {
  const Icon = ICONS[name] ?? Circle;
  return <Icon size={18} strokeWidth={2} aria-hidden="true" className={className} />;
}
