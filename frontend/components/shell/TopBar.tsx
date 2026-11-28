import { JumpTo } from "./JumpTo";
import { LanguageSwitch } from "./LanguageSwitch";
import { UserChip } from "./UserChip";

/** The light bar above every screen: jump box, language and the signed-in user. */
export function TopBar() {
  return (
    <header className="flex flex-wrap items-center gap-2 border-b border-line bg-surface px-4 py-2 md:px-8">
      <JumpTo />
      <div className="ms-auto flex items-center gap-1">
        <LanguageSwitch />
        <UserChip />
      </div>
    </header>
  );
}
