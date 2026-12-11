import { useState } from 'react';
import { folderContains, folderKey, type CatalogFolderNode } from '@shared/catalog';
import { t } from '../i18n';

interface Props {
  nodes: readonly CatalogFolderNode[];
  current: string | null;
  onSelect(path: string): void;
}

function FolderBranch({ node, depth, current, onSelect }: Omit<Props, 'nodes'> & { node: CatalogFolderNode; depth: number }) {
  const [expandedByUser, setExpandedByUser] = useState<boolean>();
  const currentBranch = current !== null && folderContains(node.path, current);
  const active = currentBranch && folderKey(node.path) === folderKey(current);
  const expanded = expandedByUser ?? (depth === 0 || currentBranch);
  const hasChildren = node.children.length > 0;
  return (
    <li>
      <div className="library-folder-row">
        {hasChildren ? (
          <button type="button" className="library-folder-disclosure" aria-expanded={expanded}
            aria-label={expanded ? t('libraryFolderTree.collapse', { name: node.name }) : t('libraryFolderTree.expand', { name: node.name })}
            onClick={() => setExpandedByUser(!expanded)}>{expanded ? '▾' : '▸'}</button>
        ) : <span className="library-folder-disclosure" aria-hidden="true" />}
        <button type="button" className={`library-side-row${active ? ' is-active' : ''}`}
          aria-current={active ? 'true' : undefined} data-testid="library-folder" title={node.path}
          onClick={() => {
            if (hasChildren) setExpandedByUser(true);
            onSelect(node.path);
          }}>{node.name} <span>{node.count}</span></button>
      </div>
      {expanded && hasChildren && (
        <ul className="library-folder-children">
          {node.children.map((child) =>
            <FolderBranch key={child.path} node={child} depth={depth + 1} current={current} onSelect={onSelect} />)}
        </ul>
      )}
    </li>
  );
}

export function LibraryFolderTree({ nodes, current, onSelect }: Props) {
  return (
    <ul className="library-folder-tree" aria-label={t('libraryFolderTree.folders')} data-testid="library-folder-tree">
      {nodes.map((node) => <FolderBranch key={node.path} node={node} depth={0} current={current} onSelect={onSelect} />)}
    </ul>
  );
}
