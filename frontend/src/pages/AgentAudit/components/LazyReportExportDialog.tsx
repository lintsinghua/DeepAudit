import { lazy, Suspense, type ComponentProps } from "react";
import { useTranslation } from "react-i18next";

const ReportExportDialog = lazy(() => import("./ReportExportDialog"));

export default function LazyReportExportDialog(props: ComponentProps<typeof ReportExportDialog>) {
  const { t: translate } = useTranslation();
  return <Suspense fallback={<div role="status" className="fixed bottom-4 right-4 z-50 rounded-md border bg-card p-3">{translate("common:uiLoading")}</div>}>
    <ReportExportDialog {...props} />
  </Suspense>;
}
