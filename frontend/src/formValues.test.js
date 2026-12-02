import test from 'node:test';
import assert from 'node:assert/strict';
import { benefitsToText, benefitsFromText } from './formValues.js';
test('benefits preserve prize amounts and commas through a review form round trip', () => {
  const benefits = ['Published prize pool: $50,000', 'Mentorship, training, and support'];
  assert.deepEqual(benefitsFromText(benefitsToText(benefits)), benefits);
});
test('blank lines are ignored without splitting a benefit', () => {
  assert.deepEqual(benefitsFromText('\n $50,000 prize \r\n\n Certificate \n'), ['$50,000 prize', 'Certificate']);
});
