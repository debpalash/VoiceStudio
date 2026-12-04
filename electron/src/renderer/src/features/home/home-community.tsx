import { Link } from '@tanstack/react-router';
import { ArrowUpRightIcon, MailIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { DiscordIcon, GitHubIcon } from '@/components/brand-icons';
import { ExternalLink } from '@/components/external-link';
import { studioCat } from '@/lib/brand';
import { SPONSORS } from '@shared/config/sponsors';
import { DISCORD_URL, EMAIL, REPO_URL } from '@shared/utils/contactLinks';

export function HomeCommunity() {
  const { t } = useTranslation();
  return (
    <div className="home-community">
      <Link to="/settings/support" className="home-community-support">
        <img src={studioCat} alt="" width={72} height={72} loading="lazy" />
        <span>{t('donate.hero_title')}</span>
        <ArrowUpRightIcon aria-hidden="true" className="size-4" />
      </Link>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {SPONSORS.length > 0 && (
            <span className="text-xs text-muted-foreground">{t('support.sponsors_title')}</span>
          )}
          {SPONSORS.map((sponsor) => (
            <ExternalLink
              key={sponsor.name}
              href={sponsor.url}
              variant="ghost"
              showIcon={false}
              className="gap-1.5 px-1"
            >
              <img src={sponsor.logoUrl} alt="" width={18} height={18} loading="lazy" />
              {sponsor.name}
            </ExternalLink>
          ))}
        </div>
        <div className="home-community-contacts">
          {[
            { href: REPO_URL, label: t('support.sourceCode'), icon: GitHubIcon },
            { href: DISCORD_URL, label: t('support.join_discord'), icon: DiscordIcon },
            { href: 'mailto:' + EMAIL, label: t('contact.email'), icon: MailIcon },
          ].map(({ href, label, icon: Icon }) => (
            <ExternalLink
              key={href}
              href={href}
              variant="ghost"
              showIcon={false}
              className="home-community-contact"
            >
              <Icon aria-hidden="true" data-slot="contact-icon" className="size-4 shrink-0" />
              {label}
            </ExternalLink>
          ))}
        </div>
      </div>
    </div>
  );
}
