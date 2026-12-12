'use strict';
// Test helper, not part of the app. Used by ImsiFieldScriptTests in
// tests/test_vxp_patcher.py.
//
// It runs the inline <script> of the form page against a minimal stand-in for
// the page, pastes each value into the IMSI box, presses the submit button and
// reports what the visitor is left with.
//
// stdin : JSON {"script": "<script text>", "maxlength": null or a number,
//               "pastes": ["...", ...]}
// stdout: JSON [{"pasted": "...", "value": "...", "blocked": true or false,
//                "alert": "..." or null}, ...]
//
// "maxlength" stands for what a browser does with that attribute on the IMSI
// box: text typed or pasted in is cut to that many characters before any
// script sees it. Pass null when the box has no such attribute.

var fs = require('fs');
var vm = require('vm');

var request = JSON.parse(fs.readFileSync(0, 'utf8'));

function element(id) {
  var listeners = {};
  return {
    id: id,
    value: '',
    files: [],
    disabled: false,
    textContent: '',
    style: {},
    addEventListener: function (type, fn) {
      (listeners[type] = listeners[type] || []).push(fn);
    },
    dispatch: function (type, event) {
      var self = this;
      (listeners[type] || []).forEach(function (fn) { fn.call(self, event); });
    },
    reset: function () {}
  };
}

var submitButton = element('submitButton');
var elements = {
  patchForm: element('patchForm'),
  loadingIndicator: element('loadingIndicator'),
  vxp_file: element('vxp_file'),
  imsi: element('imsi')
};
elements.patchForm.querySelector = function () { return submitButton; };

var alerts = [];
var sandbox = {
  document: { getElementById: function (id) { return elements[id] || null; } },
  alert: function (message) { alerts.push(String(message)); },
  setTimeout: function () {}
};

vm.runInNewContext(request.script, sandbox);

var results = request.pastes.map(function (pasted) {
  var box = elements.imsi;
  box.value = request.maxlength === null ? pasted : pasted.slice(0, request.maxlength);
  box.dispatch('input', {});
  var value = box.value;

  elements.vxp_file.files = [{ size: 1024 }];
  alerts.length = 0;
  var blocked = false;
  elements.patchForm.dispatch('submit', { preventDefault: function () { blocked = true; } });

  return { pasted: pasted, value: value, blocked: blocked, alert: alerts.length ? alerts[0] : null };
});

process.stdout.write(JSON.stringify(results));
