(function () {
    'use strict';

    document.addEventListener('DOMContentLoaded', function () {
        const provinceField = document.getElementById('id_province');
        const yearField = document.getElementById('id_admission_year');
        const examTypeField = document.getElementById('id_exam_type');
        const candidateTypeField = document.getElementById('id_candidate_type');
        const batchField = document.getElementById('id_batch');
        const admissionCodeField = document.getElementById('id_admission_code');
        const majorGroupField = document.getElementById('id_major_group');

        if (!admissionCodeField || !yearField || !examTypeField) {
            return;
        }

        const EXAM_CHOICES = [['GK', '普通高考'], ['VE', '高职分类考试']];
        const BATCH_CHOICES = [['BK', '本科批'], ['ZK', '专科批'], ['ZT', '专科提前批']];

        // 编辑场景的初始值：只在首轮回填一次，避免用户选择被覆盖
        const pending = {
            candidateType: candidateTypeField ? candidateTypeField.value : '',
            majorGroup: majorGroupField ? majorGroupField.value : ''
        };

        function csrfToken() {
            const node = document.querySelector('[name=csrfmiddlewaretoken]');
            return node ? node.value : '';
        }

        function isJiangsu() {
            return provinceField ? provinceField.value === 'JS' : false;
        }

        function setOptions(select, items, placeholder) {
            if (!select) {
                return;
            }
            const previous = select.value;
            select.innerHTML = '';
            if (!items || !items.length) {
                const option = document.createElement('option');
                option.value = '';
                option.text = placeholder || '暂无可选项';
                select.appendChild(option);
                return false;
            }
            let matched = false;
            items.forEach(function (item) {
                const option = document.createElement('option');
                option.value = item.value;
                option.text = item.label;
                if (item.value === previous) {
                    option.selected = true;
                    matched = true;
                }
                select.appendChild(option);
            });
            if (!matched) {
                select.selectedIndex = 0;
            }
            return true;
        }

        function examTypeItems() {
            return EXAM_CHOICES
                .filter(function (pair) { return !(isJiangsu() && pair[0] === 'VE'); })
                .map(function (pair) { return { value: pair[0], label: pair[1] }; });
        }

        function batchItems() {
            if (examTypeField.value === 'VE') {
                return [{ value: 'ZK', label: '专科批' }];
            }
            return BATCH_CHOICES
                .filter(function (pair) { return !(isJiangsu() && pair[0] === 'ZT'); })
                .map(function (pair) { return { value: pair[0], label: pair[1] }; });
        }

        function setProvinceExamType() {
            const items = examTypeItems();
            setOptions(examTypeField, items, '请选择考试类型');
            if (isJiangsu() && examTypeField.value === 'VE') {
                examTypeField.value = 'GK';
            }
        }

        function setBatchOptions() {
            if (!batchField) {
                return;
            }
            setOptions(batchField, batchItems(), '请选择招生批次');
            if (examTypeField.value === 'VE') {
                batchField.value = 'ZK';
            }
        }

        function syncMajorGroupState() {
            const row = document.querySelector('.form-row.field-major_group, .field-major_group');
            const isBenke = batchField ? batchField.value === 'BK' : false;
            if (row) {
                row.style.display = isBenke ? '' : 'none';
            }
            if (!majorGroupField) {
                return;
            }
            majorGroupField.required = isBenke;
            if (!isBenke) {
                majorGroupField.value = '';
            }
        }

        function refreshCandidateTypes() {
            if (!candidateTypeField) {
                return;
            }
            if (!examTypeField.value) {
                setOptions(candidateTypeField, [], '请先选择考试类型');
                return;
            }
            let url = '/core_data/api/candidate-types/?exam_type=' + encodeURIComponent(examTypeField.value);
            if (yearField.value) {
                url += '&admission_year=' + encodeURIComponent(yearField.value);
            }
            fetch(url, { headers: { 'X-CSRFToken': csrfToken() } })
                .then(function (response) { return response.json(); })
                .then(function (data) {
                    const items = (data.choices || []).map(function (pair) {
                        return { value: pair[0], label: pair[1] };
                    });
                    setOptions(candidateTypeField, items, '暂无可选考生类别');
                    if (pending.candidateType) {
                        candidateTypeField.value = pending.candidateType;
                        pending.candidateType = '';
                    }
                    updateSubmitButtonState();
                })
                .catch(function (error) { console.error('[考生类别] 加载失败:', error); });
        }

        function refreshAdmissionCodes() {
            const missing = [];
            if (provinceField && !provinceField.value) { missing.push('招生省份'); }
            if (!yearField.value) { missing.push('招生年份'); }
            if (!examTypeField.value) { missing.push('考试类型'); }
            if (batchField && !batchField.value) { missing.push('招生批次'); }
            if (missing.length) {
                setOptions(admissionCodeField, [], '请先选择' + missing.join('、'));
                if (majorGroupField) {
                    setOptions(majorGroupField, [], '请先选择招生院校（项目）代码和名称');
                }
                updateSubmitButtonState();
                return;
            }

            let url = '/core_data/api/admission-codes/?admission_year='
                + encodeURIComponent(yearField.value)
                + '&exam_type=' + encodeURIComponent(examTypeField.value);
            if (provinceField && provinceField.value) {
                url += '&province=' + encodeURIComponent(provinceField.value);
            }
            if (batchField && batchField.value) {
                url += '&batch=' + encodeURIComponent(batchField.value);
            }

            fetch(url, { headers: { 'X-CSRFToken': csrfToken() } })
                .then(function (response) { return response.json(); })
                .then(function (data) {
                    const items = (data || []).map(function (item) {
                        return { value: String(item.id), label: '(' + item.project_code + ')' + item.project_name };
                    });
                    setOptions(admissionCodeField, items, '当前条件下暂无招生项目');
                    syncMajorGroupState();
                    refreshMajorGroups();
                    updateSubmitButtonState();
                })
                .catch(function (error) { console.error('[招生院校项目] 加载失败:', error); });
        }

        function refreshMajorGroups() {
            if (!majorGroupField) {
                return;
            }
    const isBenke = batchField ? batchField.value === 'BK' : false;
    if (!isBenke) {
        setOptions(majorGroupField, [], '本科批以外的批次不设专业组');
        updateSubmitButtonState();
        return;
    }
    if (!admissionCodeField.value) {
        setOptions(majorGroupField, [], '当前条件下暂无专业组');
        updateSubmitButtonState();
        return;
    }
            let url = '/core_data/api/admission-major-groups/?admission_code_id='
                + encodeURIComponent(admissionCodeField.value);
            if (candidateTypeField && candidateTypeField.value) {
                url += '&candidate_type=' + encodeURIComponent(candidateTypeField.value);
            }
            fetch(url, { headers: { 'X-CSRFToken': csrfToken() } })
                .then(function (response) { return response.json(); })
                .then(function (data) {
                    const items = (data.data || []).map(function (group) {
                        const shown = group.subject_requirement_display || '';
                        const label = shown ? (group.group_code + ' - ' + shown) : group.group_code;
                        return { value: String(group.id), label: label };
                    });
                    setOptions(majorGroupField, items, '当前条件下暂无专业组');
                    if (pending.majorGroup) {
                        majorGroupField.value = pending.majorGroup;
                        pending.majorGroup = '';
                    }
                    updateSubmitButtonState();
                })
                .catch(function (error) { console.error('[专业组] 加载失败:', error); });
        }

        function updateSubmitButtonState() {
            const buttons = document.querySelectorAll('input[type="submit"]');
            const isBenke = batchField ? batchField.value === 'BK' : false;
            const valid = (!provinceField || !!provinceField.value)
                && !!yearField.value
                && !!examTypeField.value
                && (!candidateTypeField || !!candidateTypeField.value)
                && (!batchField || !!batchField.value)
                && !!admissionCodeField.value
                && (!isBenke || (!!majorGroupField && !!majorGroupField.value));
            Array.prototype.forEach.call(buttons, function (button) {
                button.disabled = !valid;
            });
        }

        if (provinceField) {
            provinceField.addEventListener('change', function () {
                setProvinceExamType();
                setBatchOptions();
                refreshCandidateTypes();
                refreshAdmissionCodes();
            });
        }

        yearField.addEventListener('change', function () {
            refreshCandidateTypes();
            refreshAdmissionCodes();
        });

        examTypeField.addEventListener('change', function () {
            setBatchOptions();
            refreshCandidateTypes();
            refreshAdmissionCodes();
        });

        if (candidateTypeField) {
            candidateTypeField.addEventListener('change', function () {
                refreshMajorGroups();
                updateSubmitButtonState();
            });
        }

        if (batchField) {
            batchField.addEventListener('change', function () {
                syncMajorGroupState();
                refreshAdmissionCodes();
            });
        }

        admissionCodeField.addEventListener('change', function () {
            refreshMajorGroups();
            updateSubmitButtonState();
        });

        if (majorGroupField) {
            majorGroupField.addEventListener('change', updateSubmitButtonState);
        }

        setProvinceExamType();
        setBatchOptions();
        syncMajorGroupState();
        refreshCandidateTypes();
        refreshAdmissionCodes();
    });
})();
