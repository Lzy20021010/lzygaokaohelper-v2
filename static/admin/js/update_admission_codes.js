document.addEventListener('DOMContentLoaded', function () {
    const admissionYearField = document.getElementById('id_admission_year');
    const examTypeField = document.getElementById('id_exam_type');
    const admissionCodeField = document.getElementById('id_admission_code');
    const candidateTypeField = document.getElementById('id_candidate_type');
    const provinceField = document.getElementById('id_province');

    // 江苏不设置高职分类考试（VE）：按省份裁剪考试类型选项
    function applyProvinceExamTypeFilter() {
        if (!provinceField || !examTypeField) {
            return;
        }
        const isJS = provinceField.value === 'JS';
        Array.prototype.forEach.call(examTypeField.options, function (option) {
            if (option.value !== 'VE') {
                return;
            }
            option.hidden = isJS;
            option.disabled = isJS;
        });
        if (isJS && examTypeField.value === 'VE') {
            examTypeField.value = 'GK';
        }
    }

    // 缓存初始值
    const initialAdmissionCode = admissionCodeField.value;
    const initialCandidateType = candidateTypeField.value;

    if (admissionYearField && examTypeField && admissionCodeField && candidateTypeField) {
        // 初始化时自动触发一次更新
        if (admissionYearField.value && examTypeField.value) {
            updateAdmissionCodes();
        }

        function updateAdmissionCodes() {
            const admissionYear = admissionYearField.value;
            const examType = examTypeField.value;
            const province = provinceField ? provinceField.value : '';

            if (!admissionYear || !examType || (provinceField && !province)) {
                admissionCodeField.innerHTML = '<option value="">请先选择招生省份、招生年份和考试类型</option>';
                candidateTypeField.innerHTML = '<option value="">请先选择招生院校（项目）代码和名称</option>';
                updateSubmitButtonState(); // 更新提交按钮状态
                return;
            }

            let url = `/core_data/api/admission-codes/?admission_year=${encodeURIComponent(admissionYear)}&exam_type=${encodeURIComponent(examType)}`;
            if (province) {
                url += `&province=${encodeURIComponent(province)}`;
            }
            const csrftoken = document.querySelector('[name=csrfmiddlewaretoken]').value;
            fetch(url, {
                method: 'GET',
                headers: { 'X-CSRFToken': csrftoken },
            })
            .then(response => response.json())
            .then(data => {
                admissionCodeField.innerHTML = '';
                let hasSelected = false;

                if (data.length === 0) {
                    admissionCodeField.innerHTML = '<option value="">当前年份暂无招生代码数据</option>';
                    candidateTypeField.innerHTML = '<option value="">请先选择招生院校（项目）代码和名称</option>';
                } else {
                    data.forEach((item, index) => {
                        const option = document.createElement('option');
                        option.value = item.id;
                        option.text = `(${item.project_code})${item.project_name}`;
                        // 检查是否与缓存的初始值匹配
                        if (option.value === initialAdmissionCode) {
                            option.selected = true;
                            hasSelected = true;
                        }

                        admissionCodeField.appendChild(option);
                    });

                    // 如果没有找到匹配项，默认选中第一个
                    if (!hasSelected && data.length > 0) {
                        admissionCodeField.options[0].selected = true;
                    }

                    // 手动触发 change 事件，联动更新考生类别
                    const event = new Event('change', { bubbles: true });
                    admissionCodeField.dispatchEvent(event);
                }
                updateSubmitButtonState(); // 更新提交按钮状态
            })
            .catch(error => console.error('Error fetching admission codes:', error));
        }

        function updateCandidateTypes(admissionCodeId) {
            const url = `/core_data/api/candidate-types/?admission_code_id=${encodeURIComponent(admissionCodeId)}`;
            const csrftoken = document.querySelector('[name=csrfmiddlewaretoken]').value;
            fetch(url, {
                method: 'GET',
                headers: { 'X-CSRFToken': csrftoken },
            })
            .then(response => response.json())
            .then(data => {
                candidateTypeField.innerHTML = '';
                let hasSelected = false;

                if (data.choices && data.choices.length > 0) {
                    data.choices.forEach(item => {
                        const option = document.createElement('option');
                        option.value = item[0];
                        option.text = item[1];

                        // 检查是否与缓存的初始值匹配
                        if (option.value === initialCandidateType) {
                            option.selected = true;
                            hasSelected = true;
                        }

                        candidateTypeField.appendChild(option);
                    });

                    // 如果没有找到匹配项，默认选中第一个
                    if (!hasSelected && data.choices.length > 0) {
                        candidateTypeField.options[0].selected = true;
                    }
                } else {
                    candidateTypeField.innerHTML = '<option value="">暂无可选考生类别</option>';
                }
                updateSubmitButtonState(); // 更新提交按钮状态
            })
            .catch(error => console.error('Error fetching candidate types:', error));
        }

        // 监听字段变化
        if (provinceField) {
            provinceField.addEventListener('change', function () {
                applyProvinceExamTypeFilter();
                updateAdmissionCodes();
            });
        }
        admissionYearField.addEventListener('change', updateAdmissionCodes);
        examTypeField.addEventListener('change', updateAdmissionCodes);
        admissionCodeField.addEventListener('change', function () {
            const selectedAdmissionCode = admissionCodeField.value;
            if (selectedAdmissionCode) {
                updateCandidateTypes(selectedAdmissionCode);
            } else {
                candidateTypeField.innerHTML = '<option value="">请先选择招生院校（项目）代码和名称</option>';
                updateSubmitButtonState(); // 更新提交按钮状态
            }
        });

        candidateTypeField.addEventListener('change', updateSubmitButtonState);

        // 页面加载时初始化
        applyProvinceExamTypeFilter();
        updateAdmissionCodes();
    }

    // 更新提交按钮状态的函数
    function updateSubmitButtonState() {
        const submitButtons = document.querySelectorAll('input[type="submit"]'); // 选中所有提交按钮
        const isValid =
            (!provinceField || provinceField.value) &&
            admissionYearField.value &&
            examTypeField.value &&
            admissionCodeField.value &&
            candidateTypeField.value &&
            candidateTypeField.value !== 'default';

        submitButtons.forEach(button => {
            button.disabled = !isValid; // 禁用或启用按钮
        });
    }
});