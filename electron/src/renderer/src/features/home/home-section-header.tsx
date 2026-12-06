import { ArrowRightIcon } from 'lucide-react';
import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';

/** One header style for every Home section: a plain title and an optional "All →" link. */
export function HomeSectionHeader({
  id,
  title,
  allTo,
}: {
  id?: string;
  title: string;
  allTo?: string;
}) {
  const { t } = useTranslation();
  return (
    <div className="home-section-header">
      <h2 id={id}>{title}</h2>
      {allTo && (
        <Link to={allTo} className="home-see-all">
          {t('projects.all')}
          <ArrowRightIcon aria-hidden="true" />
        </Link>
      )}
    </div>
  );
}
