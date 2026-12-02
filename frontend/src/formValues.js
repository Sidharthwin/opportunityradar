// Benefits can contain commas in amounts or prose; keep one complete benefit per line.
export const benefitsToText = (values = []) => values.join('\n');
export const benefitsFromText = (text = '') => text.split(/\r?\n/).map(value => value.trim()).filter(Boolean);
