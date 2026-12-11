# App names and icons

The shared frontend app adapter supplies report labels, table labels and filter icons. It does not rewrite recorded source values. The backend applies the explicit Office/M365 and Outlook aliases before grouping and filtering, including existing active revision facts; the frontend keeps the value supplied by that API for filters.

- `codechat`, `copilotcode` and Copilot Code share the bundled Copilot icon.
- Planner uses [the current Planner icon](https://www.mscloudlogos.com/logos/planner/planner.png).
- `M365AdminCenter` is displayed as Microsoft 365 admin centre and uses [the admin-centre icon](https://www.mscloudlogos.com/logos/microsoft-365-admin-center/microsoft-365-admin.png).
- Office, M365App and earlier M365 Copilot App labels count together as **Microsoft 365 Copilot app**. Outlook side pane counts as **Outlook**. Distinct conversations are counted after normalisation, never by adding old per-app conversation totals.
- Edge uses the bundled [Microsoft Edge logo](https://github.com/loryanstrant/MicrosoftCloudLogos/blob/main/logos/edge/microsoft-edge.png), converted losslessly from the catalogue asset to PNG.
- Researcher uses the genuine [Researcher logo](https://www.mscloudlogos.com/logos/copilot-researcher/copilot-researcher.png) in normal app graphs, labels and existing App selectors. Exact Purview identity, not BizChat or Office alone, supplies its reporting classification.
- Other bundled assets come from [Microsoft Cloud Logos](https://www.mscloudlogos.com/). Product marks remain their respective owners' property.

Usage and Where it is used exclude admin-centre, predictive and unresolved ProactiveChat classes. The ProactiveChat exclusion is not a claim that those prompts are automated. Other reports can therefore offer app choices absent from those two reports. A common icon mapping must not silently widen those reporting populations.

About prefers the immutable image build stamp over runtime environment variables. Local unbaked builds can explicitly supply a stamp; when none exists the page identifies a development build rather than inventing a date.
