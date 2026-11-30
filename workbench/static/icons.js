/* 内联 SVG 图标集：无依赖、无字体、颜色跟随 currentColor。
 笔画 1.6 / 24 网格 / 圆头圆角，对齐 AlignUI 的线性图标语气。 */

const P = {
  layers: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
  flag: '<path d="M5 21V4"/><path d="M5 4h11l-1.6 4L16 12H5"/>',
  book: '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H19v15H6.5A2.5 2.5 0 0 0 4 20.5z"/><path d="M4 20.5A2.5 2.5 0 0 1 6.5 18H19v3H6.5"/>',
  users: '<circle cx="9.5" cy="8" r="3.2"/><path d="M3.5 20c0-3.3 2.7-5.2 6-5.2s6 1.9 6 5.2"/><circle cx="17.5" cy="8.5" r="2.4"/><path d="M17.5 14.6c2.3 0 3.9 1.5 3.9 3.9"/>',
  briefcase: '<rect x="3" y="7" width="18" height="13" rx="2.5"/><path d="M9 7V5.4A1.4 1.4 0 0 1 10.4 4h3.2A1.4 1.4 0 0 1 15 5.4V7"/><path d="M3 12h18"/>',
  grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>',
  heart: '<path d="M12 20.3S4.5 15.8 4.5 10.6A4.1 4.1 0 0 1 12 8a4.1 4.1 0 0 1 7.5 2.6c0 5.2-7.5 9.7-7.5 9.7z"/>',
  archive: '<rect x="3" y="4" width="18" height="4.5" rx="1.6"/><path d="M5 8.5V19a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.5"/><path d="M10 12.5h4"/>',
  calendar: '<rect x="3.5" y="5" width="17" height="16" rx="3"/><path d="M8 3v4M16 3v4M3.5 10h17"/>',
  inbox: '<path d="M3.5 12.5l2.7-7A2 2 0 0 1 8.1 4h7.8a2 2 0 0 1 1.9 1.5l2.7 7"/><path d="M3.5 12.5V18a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-5.5"/><path d="M3.5 12.5h4.8l1 2.2h5.4l1-2.2h4.8"/>',
  file: '<path d="M6 3.5h7.5L18.5 8v12.5h-12.5z"/><path d="M13.5 3.5V8h5"/><path d="M9 13h6M9 16.5h4.5"/>',
  sparkles: '<path d="M11.5 3.5l1.7 4.6 4.6 1.7-4.6 1.7-1.7 4.6-1.7-4.6L5.2 9.8l4.6-1.7z"/><path d="M18 14.5l.9 2.3 2.3.9-2.3.9-.9 2.3-.9-2.3-2.3-.9 2.3-.9z"/>',
  import: '<path d="M12 4v9.5"/><path d="M8.2 10l3.8 3.8L15.8 10"/><path d="M4.5 16v2a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-2"/>',
  search: '<circle cx="11" cy="11" r="6.8"/><path d="M16.2 16.2L21 21"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  send: '<path d="M21 3L10.5 13.5"/><path d="M21 3l-6.8 18-3.7-7.5L3 9.8z"/>',
  check: '<path d="M4.5 12.5l4.7 4.7L19.5 6.9"/>',
  trash: '<path d="M4 7h16"/><path d="M9.5 7V4.8h5V7"/><path d="M6.5 7l.9 12.2h9.2L17.5 7"/>',
  copy: '<rect x="8.5" y="8.5" width="11.5" height="11.5" rx="2.5"/><path d="M5.5 15.5V6a2 2 0 0 1 2-2h8"/>',
  external: '<path d="M14 4h6v6"/><path d="M20 4l-8.5 8.5"/><path d="M18 14.5V18a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h3.5"/>',
  folder: '<path d="M4 7.5A2.5 2.5 0 0 1 6.5 5h3l2 2.2h7A2.5 2.5 0 0 1 21 9.7v8A2.5 2.5 0 0 1 18.5 20h-12A2.5 2.5 0 0 1 4 17.5z"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.6-5.9"/><path d="M20 4v4.6h-4.6"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  tag: '<path d="M3.5 12l8.6-8.5h6.4a2 2 0 0 1 2 2v6.3L12 20.5z"/><circle cx="16" cy="8" r="1.3"/>',
  clock: '<circle cx="12" cy="12" r="8.6"/><path d="M12 7.4V12l3.2 2"/>',
  activity: '<path d="M3 12h3.6L9 5.8l4 12.4 2.4-6.2H21"/>',
  link: '<path d="M10.5 13.5a4 4 0 0 0 5.6 0l3-3a4 4 0 0 0-5.6-5.6l-1.2 1.2"/><path d="M13.5 10.5a4 4 0 0 0-5.6 0l-3 3a4 4 0 0 0 5.6 5.6l1.2-1.2"/>',
  robot: '<rect x="4.5" y="8" width="15" height="11" rx="3"/><path d="M12 8V5"/><circle cx="12" cy="3.6" r="1.2"/><path d="M9.3 13h.01M14.7 13h.01"/><path d="M9.5 16.2h5"/>',
  chevron: '<path d="M9 5.5l6.5 6.5L9 18.5"/>',
  pin: '<path d="M12 21s6.5-6 6.5-10.5a6.5 6.5 0 1 0-13 0C5.5 15 12 21 12 21z"/><circle cx="12" cy="10.3" r="2.3"/>',
  camera: '<rect x="3.5" y="6.5" width="17" height="13" rx="3"/><circle cx="12" cy="13" r="3.4"/><path d="M8.5 6.5l1.2-2h4.6l1.2 2"/>',
  note: '<path d="M5 4.5h9.5L19 9v10.5H5z"/><path d="M14 4.5V9h4.5"/><path d="M8.5 13h7M8.5 16.5h4.5"/>',
  target: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.4"/><circle cx="12" cy="12" r="1"/>',
  pencil: '<path d="M4 20l.9-4.2L15.6 5.1a2.2 2.2 0 0 1 3.1 0l.2.2a2.2 2.2 0 0 1 0 3.1L8.2 19.1z"/><path d="M14.2 6.6l3.2 3.2"/>',
  sliders: '<path d="M4 7h9M17 7h3"/><path d="M4 17h4M12 17h8"/><circle cx="15" cy="7" r="2.2"/><circle cx="10" cy="17" r="2.2"/>'
};

export function WB_ICON(name, cls) {
  const body = P[name] || P.note;
  return '<svg class="icon' + (cls ? ' ' + cls : '') + '" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' + body + '</svg>';
}

export const WB_CAT_ICON = {
  party_affairs: "flag",
  academic: "book",
  study: "book",
  student_work: "users",
  career: "briefcase",
  work: "briefcase",
  workbench: "grid",
  life: "heart",
  all: "layers",
  archived: "archive"
};
export const WB_ICON_NAMES = Object.keys(P);

// 自定义分类可选的内置图标，固定 20 个
export const WB_CATEGORY_ICON_CHOICES = [
  "book", "briefcase", "users", "flag", "grid",
  "heart", "layers", "calendar", "clock", "target",
  "activity", "note", "file", "folder", "tag",
  "link", "pin", "sparkles", "archive", "check"
];
