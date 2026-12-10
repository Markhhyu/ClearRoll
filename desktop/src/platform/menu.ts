import { Menu, MenuItem, PredefinedMenuItem, Submenu } from '@tauri-apps/api/menu';

export type MenuHandle = Menu;
export type ActionHandle = MenuItem;
export type SubmenuHandle = Submenu;
export type MenuEntry = ActionHandle | PredefinedMenuItem | SubmenuHandle;

export const createMenu = (items: SubmenuHandle[]) => Menu.new({ items });
export const createAction = (text: string, action: () => void, accelerator?: string) =>
  MenuItem.new({ text, action, accelerator });
export const createSeparator = () => PredefinedMenuItem.new({ item: 'Separator' });
export const createSubmenu = (text: string, items: readonly MenuEntry[]) => Submenu.new({ text, items: [...items] });
