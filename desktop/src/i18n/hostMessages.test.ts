// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { localizedName, setLanguage, t } from './index';
import { hostMessage } from './hostMessages';

afterEach(() => setLanguage('english'));

it('formats interpolated messages in both languages without expanding the file name', () => {
  const sourceName = 'A & B {{groups}}.ARW';
  expect(t('clipboard.copiedGroups', { groups: 2, sourceName })).toBe('Copied 2 groups from A & B {{groups}}.ARW.');
  setLanguage('simplifiedChinese');
  expect(t('clipboard.copiedGroups', { groups: 2, sourceName })).toBe('已从 A & B {{groups}}.ARW 拷贝 2 组设置。');
  expect(localizedName({ en: sourceName, zh: '' })).toBe(sourceName);
});

describe('hostMessage', () => {
  it('returns the host text unchanged in English', () => {
    setLanguage('english');
    expect(hostMessage('camera profile was not matched uniquely')).toBe('camera profile was not matched uniquely');
    expect(hostMessage('not found: D:/a.NEF')).toBe('not found: D:/a.NEF');
  });
  it('translates known texts in Chinese and keeps the detail of prefixed ones', () => {
    setLanguage('simplifiedChinese');
    expect(hostMessage('camera profile was not matched uniquely')).toBe('没有唯一匹配到相机配置文件');
    expect(hostMessage('manually selected camera is not in the lens database')).toBe('手动指定的相机不在镜头数据库内');
    expect(hostMessage('manually selected lens is not in the lens database')).toBe('手动指定的镜头不在镜头数据库内');
    expect(hostMessage('not found: D:/a.NEF')).toBe('找不到文件：D:/a.NEF');
    expect(hostMessage('lens correction: lens profile was not matched uniquely')).toBe('镜头校正：没有唯一匹配到镜头配置文件');
  });
  it('passes an unknown text through, so no host message is hidden', () => {
    setLanguage('simplifiedChinese');
    expect(hostMessage('TIFF strip outside file')).toBe('TIFF strip outside file');
    expect(hostMessage('')).toBe('');
  });
  it('never meets Object.prototype: a file named like a built-in property is a file name', () => {
    setLanguage('simplifiedChinese');
    for (const name of ['constructor', 'toString', '__proto__', 'hasOwnProperty', 'valueOf'])
      expect(hostMessage(`not found: ${name}`)).toBe(`找不到文件：${name}`);
    expect(hostMessage('constructor')).toBe('constructor');
  });
});
