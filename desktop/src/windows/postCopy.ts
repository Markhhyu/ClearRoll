import { t } from '../i18n';
import type { Channel, Mood } from '@shared/publication';

export function suggestPost(channel: Channel, name: string, mood: Mood, detail: string, film?: string) {
  const hook = t(`post.hook.${mood}`);
  const title = t(`post.headline.${mood}`, { name });
  const moment = detail.trim();
  const credit = film ? t('post.film', { film }) : '';
  const tags = t('post.hashtags') + ' ' + t(`post.tag.${mood}`);
  const paragraphs = (...lines: string[]) => lines.filter(Boolean).join('\n\n');
  switch (channel) {
    case 'rednote': return { title, body: paragraphs(moment, hook, credit, t('post.note')), tags };
    case 'douyin': return { title: '', body: paragraphs(hook, moment), tags };
    case 'wechat': return { title, body: paragraphs(moment, hook, t('post.essay', { name }), credit), tags: '' };
    case 'instagram': return { title: '', body: paragraphs(moment || hook, credit),
      tags: '#portraitphotography #portraitseries ' + { light: '#everydaymoments', fun: '#outtakes', quiet: '#quietmoments' }[mood] };
    case 'zhihu': return { title: t('post.question'),
      body: paragraphs(t('post.answer', { name }), moment, t('post.tip'), credit), tags: '' };
  }
}
