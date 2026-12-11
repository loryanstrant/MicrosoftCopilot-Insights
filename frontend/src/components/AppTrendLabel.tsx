import { copilotAppLogo, copilotAppName } from "../lib/copilotApps";

export default function AppTrendLabel({ app }: { app: string }) {
  const name = copilotAppName(app);
  const logo = copilotAppLogo(app);
  return (
    <span className="inline-flex max-w-full items-center gap-2 align-middle">
      {logo && <img src={logo} alt="" width={16} height={16} className="shrink-0 object-contain" />}
      <span className="truncate" title={name}>{name}</span>
    </span>
  );
}
