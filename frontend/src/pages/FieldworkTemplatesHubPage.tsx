import { useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { FileStack } from 'lucide-react';
import {
  AppPageHeader,
  AppTabs,
  uiCx,
  uiSpacing,
} from '@/components/ui';
import FormTemplatesPage from '@/pages/FormTemplatesPage';

type BusinessLine = 'construction' | 'repairs_maintenance';

type Props = {
  businessLine: BusinessLine;
};

const TAB_ASSESSMENTS = 'assessments';
const TAB_COMPLETION = 'completion';

const ASSESSMENT_CATEGORIES = ['site_assessment', 'work_report'];
const COMPLETION_CATEGORIES = ['completion_report'];

export default function FieldworkTemplatesHubPage({ businessLine }: Props) {
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = useMemo(() => {
    const raw = (searchParams.get('tab') || TAB_ASSESSMENTS).trim().toLowerCase();
    if (raw === TAB_COMPLETION) return TAB_COMPLETION;
    return TAB_ASSESSMENTS;
  }, [searchParams]);

  const setTab = (key: string) => {
    const params = new URLSearchParams(searchParams);
    if (key === TAB_ASSESSMENTS) params.delete('tab');
    else params.set('tab', key);
    // Drop sort/dir from assessments list when switching away
    if (key !== TAB_ASSESSMENTS) {
      params.delete('sort');
      params.delete('dir');
    }
    setSearchParams(params, { replace: true });
  };

  const lineLabel = businessLine === 'construction' ? 'Production' : 'R&M';

  return (
    <div className={uiCx('w-full min-w-0', uiSpacing.pageStack, 'min-h-full bg-gray-50')}>
      <AppPageHeader
        title="Templates"
        subtitle={`${lineLabel}: Fieldwork assessments and Completion reports.`}
        icon={<FileStack className="h-4 w-4" />}
      />

      <AppTabs
        tabs={[
          { key: TAB_ASSESSMENTS, label: 'Assessments' },
          { key: TAB_COMPLETION, label: 'Completion' },
        ]}
        value={tab}
        onChange={setTab}
      />

      {tab === TAB_COMPLETION ? (
        <div className={uiSpacing.pageStack}>
          <p className="text-sm text-gray-600">
            Completion Report templates. The foreman fills one out with Complete work; submitting it sends the
            project to Completion Review.
          </p>
          <FormTemplatesPage
            variant="fieldwork"
            businessLine={businessLine}
            categories={COMPLETION_CATEGORIES}
            newCategory="completion_report"
            embedded
          />
        </div>
      ) : (
        <div className={uiSpacing.pageStack}>
          <p className="text-sm text-gray-600">
            Site Assessment and Work Report form templates for fieldwork.
          </p>
          <FormTemplatesPage
            variant="fieldwork"
            businessLine={businessLine}
            categories={ASSESSMENT_CATEGORIES}
            newCategory="site_assessment"
            embedded
          />
        </div>
      )}
    </div>
  );
}
