import { runRendererTask } from '@/lib/global-error-recovery';
import {
  ArrowUpRightIcon,
  CheckIcon,
  CoffeeIcon,
  CreditCardIcon,
  Globe2Icon,
  HeartIcon,
  LightbulbIcon,
  MailIcon,
  MessagesSquareIcon,
  RadioIcon,
  ShieldCheckIcon,
  StarIcon,
} from 'lucide-react';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { brandIcon, studioCat } from '@/lib/brand';
import { ReportBug } from '@/components/report-bug';
import { ExternalLink } from '@/components/external-link';
import { GITHUB_SPONSORS_URL, KOFI_URL, PAYPAL_URL } from '@shared/utils/donateLinks';
import { SPONSORS, SPONSOR_TIERS, SPONSOR_CONTACT } from '@shared/config/sponsors';
import {
  ISSUES_URL,
  REPO_URL,
  DISCORD_URL,
  SECURITY_URL,
  EMAIL,
  WEBSITE_URL,
  X_URL,
} from '@shared/utils/contactLinks';
import './support-settings.css';

export function SupportSettings() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [amount, setAmount] = useState<number | 'custom' | null>(null);
  const sponsorGroups = [...SPONSOR_TIERS, '']
    .map((tier) => ({
      tier,
      sponsors: SPONSORS.filter((sponsor) =>
        tier ? sponsor.tier === tier : !SPONSOR_TIERS.includes(sponsor.tier),
      ),
    }))
    .filter((group) => group.sponsors.length);
  const channels = [
    ['contact.feature_cta', ISSUES_URL, LightbulbIcon],
    ['contact.email', 'mailto:' + EMAIL, MailIcon],
    ['contact.security_cta', SECURITY_URL, ShieldCheckIcon],
    ['contact.community_cta', DISCORD_URL, MessagesSquareIcon],
    ['support.star_github', REPO_URL, StarIcon],
    ['contact.follow_cta', X_URL, RadioIcon],
    ['contact.website', WEBSITE_URL, Globe2Icon],
  ] as const;

  return (
    <div className="support-studio">
      <header className="support-intro">
        <div>
          <div className="mb-2 flex items-center gap-2 text-sm font-semibold">
            <img src={brandIcon} alt="" width={22} height={22} />
            {t('app.name')}
          </div>
          <h2>{t('donate.hero_title')}</h2>
          <div className="mt-2 flex flex-wrap gap-x-4">
            <ExternalLink href={REPO_URL + '/blob/main/.github/CONTRIBUTING.md'} variant="link" className="px-0">
              {t('support.contributing')}
            </ExternalLink>
            <ExternalLink href={REPO_URL + '/blob/main/LICENSE'} variant="link" className="px-0">
              AGPL-3.0
            </ExternalLink>
          </div>
        </div>
        <img className="support-cat" src={studioCat} alt="" width={128} height={128} />
      </header>

      <section className="support-giving" aria-labelledby="support-giving-heading">
        <div className="support-checkout">
          <h2 id="support-giving-heading">{t('donate.suggested_title')}</h2>
          <div className="support-amounts" role="group" aria-label={t('donate.suggested_title')}>
            {[10, 20, 50, 'custom' as const].map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={amount === value}
                onClick={() => setAmount(amount === value ? null : value)}
              >
                <CheckIcon aria-hidden="true" className="support-selected" />
                <span>{value === 'custom' ? t('donate.custom') : '$' + value}</span>
              </button>
            ))}
          </div>
          <p className="support-payment-note">
            {typeof amount === 'number'
              ? t('donate.choose_method_amount', { amount })
              : t('donate.choose_method')}
          </p>
          <div className="support-payments" role="group" aria-label={t('donate.choose_method')}>
            <ExternalLink href={GITHUB_SPONSORS_URL}>
              <HeartIcon aria-hidden="true" />
              GitHub Sponsors
            </ExternalLink>
            <ExternalLink href={KOFI_URL}>
              <CoffeeIcon aria-hidden="true" />
              Ko-fi
            </ExternalLink>
            <ExternalLink
              href={typeof amount === 'number' ? PAYPAL_URL + '/' + amount : PAYPAL_URL}
            >
              <CreditCardIcon aria-hidden="true" />
              PayPal
            </ExternalLink>
          </div>
        </div>
      </section>
      <section className="support-sponsors" aria-labelledby="support-sponsors-heading">
        <div className="support-section-heading">
          <h2 id="support-sponsors-heading">{t('support.sponsors_title')}</h2>
          <ExternalLink href={SPONSOR_CONTACT.githubIssue} variant="link">
            {t('support.sponsors_become')}
          </ExternalLink>
        </div>
        {SPONSORS.length === 0 && <p>{t('support.sponsors_empty_title')}</p>}
        {sponsorGroups.map(({ tier, sponsors }) => (
          <div key={tier} className="support-sponsor-group">
            {tier && <h3>{t('support.sponsors_tier_' + tier)}</h3>}
            <div>
              {sponsors.map((sponsor) => (
                <ExternalLink key={sponsor.url} href={sponsor.url} variant="ghost" showIcon={false}>
                  <img src={sponsor.logoUrl} alt="" loading="lazy" />
                  {sponsor.name}
                </ExternalLink>
              ))}
            </div>
          </div>
        ))}
      </section>
      <section className="support-license" aria-labelledby="support-pro-heading">
        <h2 id="support-pro-heading">{t('proPage.title')}</h2>
        <button
          type="button"
          onClick={() => runRendererTask('Open Pro', () => navigate({ to: '/pro' }))}
          className="support-pro-action"
        >
          {t('supportPlans.get_pro')}
          <ArrowUpRightIcon aria-hidden="true" className="size-3" />
        </button>
      </section>

      <section className="support-contact" aria-labelledby="support-contact-heading">
        <div className="support-section-heading">
          <h2 id="support-contact-heading">{t('contact.channels_label')}</h2>
        </div>
        <div className="support-channel-grid">
          <ReportBug variant="ghost" />
          {channels.map(([label, href, Icon]) => (
            <ExternalLink key={href} href={href} variant="ghost" showIcon={false}>
              <Icon aria-hidden="true" />
              <span>{t(label)}</span>
            </ExternalLink>
          ))}
        </div>
      </section>
    </div>
  );
}
