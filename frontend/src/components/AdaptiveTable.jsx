import React, { Children, cloneElement, isValidElement } from 'react';

// Keep a single set of rows/media elements at every width. CSS changes the
// layout to labelled cards without unmounting a playing recording.
export default function AdaptiveTable({ headings, widths, children, className = '' }) {
  const rows = Children.map(children, (row) => {
    if (!isValidElement(row)) return row;
    const cells = Children.toArray(row.props.children);
    const empty = cells.length === 1 && cells[0]?.props?.colSpan > 1;
    return cloneElement(row, { role: 'row', 'data-empty': empty || undefined }, cells.map((cell, index) => (
      isValidElement(cell) ? cloneElement(cell, { role: 'cell', 'data-label': empty ? undefined : headings[index] }) : cell
    )));
  });
  return <div className={`responsive-table ${className}`}>
    <table role="table" className="w-full text-left text-xs">
      {widths && <colgroup>{widths.map((width, index) => <col key={index} style={{width: `${width}%`}} />)}</colgroup>}
      <thead role="rowgroup"><tr role="row" className="border-b border-line text-muted">{headings.map((heading) => <th key={heading} role="columnheader" scope="col" className="py-2 px-2">{heading}</th>)}</tr></thead>
      <tbody role="rowgroup">{rows}</tbody>
    </table>
  </div>;
}
