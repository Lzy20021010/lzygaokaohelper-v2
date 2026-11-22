(function () {
    'use strict';

    function onReady(handler) {
        if (document.readyState !== 'loading') {
            handler();
        } else {
            document.addEventListener('DOMContentLoaded', handler);
        }
    }

    onReady(function () {
        var provinceSelect = document.getElementById('id_province');
        if (!provinceSelect) {
            return;
        }
        var examTypeSelect = document.getElementById('id_exam_type');

        function isJiangsu() {
            return provinceSelect.value === 'JS';
        }

        function forbidOption(select, value, forbid) {
            if (!select) {
                return;
            }
            Array.prototype.forEach.call(select.options, function (option) {
                if (option.value !== value) {
                    return;
                }
                option.hidden = forbid;
                option.disabled = forbid;
            });
            if (forbid && select.value === value) {
                var fallback = null;
                Array.prototype.forEach.call(select.options, function (option) {
                    if (!fallback && option.value && !option.disabled) {
                        fallback = option;
                    }
                });
                if (fallback) {
                    select.value = fallback.value;
                    select.dispatchEvent(new Event('change'));
                }
            }
        }

        function applyBatchRule() {
            var forbid = isJiangsu();
            Array.prototype.forEach.call(
                document.querySelectorAll('input[name="batch"]'),
                function (box) {
                    if (box.value !== 'ZT') {
                        return;
                    }
                    box.disabled = forbid;
                    if (forbid && box.checked) {
                        box.checked = false;
                    }
                    var label = box.closest('label');
                    if (label) {
                        label.style.display = forbid ? 'none' : '';
                    }
                }
            );
            forbidOption(document.getElementById('id_batch'), 'ZT', forbid);
        }

        function applyRules() {
            forbidOption(examTypeSelect, 'VE', isJiangsu());
            applyBatchRule();
        }

        provinceSelect.addEventListener('change', applyRules);
        applyRules();
    });
})();
