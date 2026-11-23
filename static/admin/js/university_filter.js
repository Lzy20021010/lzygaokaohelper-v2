document.addEventListener('DOMContentLoaded', function () {
    const admissionYearInput = document.getElementById('id_admission_year');
    const examTypeSelect = document.getElementById('id_exam_type');
    const universityRegionSelect = document.getElementById('id_university_region');
    const universityLevelSelect = document.getElementById('id_university_level');
    const universitySelect = document.getElementById('id_university');
    const provinceSelect = document.getElementById('id_province');

    // 江苏不设置高职分类考试（VE）：按省份裁剪考试类型选项
    function applyProvinceExamTypeFilter() {
        if (!provinceSelect || !examTypeSelect) {
            return;
        }
        const isJS = provinceSelect.value === 'JS';
        Array.prototype.forEach.call(examTypeSelect.options, function (option) {
            if (option.value !== 'VE') {
                return;
            }
            if (isJS) {
                option.hidden = true;
                option.disabled = true;
            } else {
                option.hidden = false;
                option.disabled = false;
            }
        });
        if (isJS && examTypeSelect.value === 'VE') {
            examTypeSelect.value = 'GK';
            examTypeSelect.dispatchEvent(new Event('change'));
        }
    }

    // 江苏不设专科提前批：按省份裁剪招生批次候选（多选为若干复选框）
    function applyProvinceBatchFilter() {
        const boxes = document.querySelectorAll('input[name="batch"]');
        if (!boxes.length) {
            return;
        }
        const isJS = provinceSelect && provinceSelect.value === 'JS';
        Array.prototype.forEach.call(boxes, function (box) {
            if (box.value !== 'ZT') {
                return;
            }
            box.disabled = isJS;
            if (isJS && box.checked) {
                box.checked = false;
            }
            const row = box.closest('label') || box.parentElement;
            if (row) {
                row.style.display = isJS ? 'none' : '';
            }
        });
    }

    // 高职分类考试只有专科批：锁定为专科批，但保持该复选框可提交
    function applyExamTypeBatchFilter() {
        const boxes = document.querySelectorAll('input[name="batch"]');
        if (!boxes.length || !examTypeSelect) {
            return;
        }
        const isVE = examTypeSelect.value === 'VE';
        Array.prototype.forEach.call(boxes, function (box) {
            const row = box.closest('label') || box.parentElement;
            if (box.value === 'ZK') {
                // VE 下勾选专科批，且【不禁用】：disabled 的 checkbox 不会随表单提交
                if (isVE) {
                    box.checked = true;
                }
                box.disabled = false;
                if (row) {
                    row.style.display = '';
                }
                return;
            }
            // 非专科批：VE 下禁用并取消勾选，GK 下恢复
            box.disabled = isVE;
            if (isVE) {
                box.checked = false;
            }
            if (row) {
                row.style.display = isVE ? 'none' : '';
            }
        });
    }

    // 检测是否为只读模式（仅针对无权限的只读，不包括联动禁用）
    function isReadOnlyMode() {
        // 只有在编辑模式下且字段被设置为 readOnly 时才视为只读模式
        // 不包括因考试类型切换而被 disabled 的情况
        const isExamTypeVE = examTypeSelect.value === 'VE';
        
        // 如果是 VE 类型，地区字段会被禁用，这不是只读模式
        if (isExamTypeVE && universityRegionSelect.disabled) {
            return false;
        }
        
        // 真正的只读模式是字段被设置为 readOnly 属性
        return universityRegionSelect.readOnly || universityLevelSelect.readOnly;
    }

    // 设置年份范围和默认值
    if (admissionYearInput) {
        const currentYear = new Date().getFullYear();
        admissionYearInput.min = 2022;
        admissionYearInput.max = currentYear;
        // 仅在新增模式下设置默认值为当前年份，编辑模式下由 Django 表单自动填充
    }

    // VE 下院校所在地区锁定为福建，同时用隐藏域保证必填字段能提交
    function applyVERegionLock() {
        if (!universityRegionSelect) {
            return;
        }
        const isVE = examTypeSelect.value === 'VE';
        let hidden = document.getElementById('id_university_region_ve');
        if (isVE) {
            universityRegionSelect.value = '福建';
            universityRegionSelect.disabled = true;
            universityRegionSelect.readOnly = true;
            if (!hidden) {
                hidden = document.createElement('input');
                hidden.type = 'hidden';
                hidden.id = 'id_university_region_ve';
                hidden.name = 'university_region';
                universityRegionSelect.parentNode.appendChild(hidden);
            }
            hidden.value = '福建';
        } else {
            universityRegionSelect.disabled = false;
            universityRegionSelect.readOnly = false;
            if (hidden && hidden.parentNode) {
                hidden.parentNode.removeChild(hidden);
            }
        }
    }

    // 分离默认值设置逻辑
    function setDefaultValues(examType, forceDefaults = false) {
        if (examType === 'GK') {
            universityRegionSelect.value = forceDefaults ? '福建' : universityRegionSelect.value || '福建';
            universityLevelSelect.value = forceDefaults ? 'UG' : universityLevelSelect.value || 'UG';
            universityRegionSelect.disabled = false;
            universityRegionSelect.readOnly = false;
        } else if (examType === 'VE') {
            universityLevelSelect.value = forceDefaults ? 'JC' : universityLevelSelect.value || 'JC';
            applyVERegionLock();
        }
    }

    function updateUniversityOptions(examType, region = null, level = null, selectedUniversityId = null, isEditMode = false) {
        let url = '/core_data/api/unified_university_api/';
        const params = new URLSearchParams();

        // 高职分类考试强制使用福建
        if (examType === 'VE') {
            region = '福建';
            // 新增模式下且未指定层次时使用专科作为默认值
            if (!isEditMode && !level) {
                level = 'JC';
            }
        }

        const currentRegion = region !== null ? region : universityRegionSelect.value;
        const currentLevel = level !== null ? level : universityLevelSelect.value;

        if (examType) params.append('exam_type', examType);
        if (currentRegion) params.append('region', currentRegion);
        if (currentLevel) params.append('level', currentLevel);
        // 高职分类考试必须传递 governing_body 参数，使用英文逗号分隔
        if (examType === 'VE') {
            params.append('governing_body', '福建省,福建省教育厅');
        }
        if (selectedUniversityId) params.append('selected_university_id', selectedUniversityId);
        if (isEditMode) params.append('is_edit_mode', 'true');

        url += '?' + params.toString();

        fetch(url)
            .then(response => response.json())
            .then(data => {
                // 在只读模式下，直接设置显示值而不更新选项
                if (isReadOnlyMode()) {
                    if (data.selected_region) {
                        universityRegionSelect.value = data.selected_region;
                    }
                    if (data.selected_level) {
                        universityLevelSelect.value = data.selected_level;
                    }
                    return; // 只读模式下不执行其他操作
                }
                // 严格按照顺序更新各个下拉框
                // 步骤 1: 清空并更新院校下拉框
                universitySelect.innerHTML = '';
                if (data.universities && data.universities.length > 0) {
                    data.universities.forEach((university, index) => {
                        const option = document.createElement('option');
                        option.value = university.id;
                        option.textContent = university.name;
                        universitySelect.appendChild(option);
                        if (index === 0) {
                        }
                    });
                } else {
                    // 如果没有数据，添加提示
                    const option = document.createElement('option');
                    option.textContent = '暂无符合条件的院校';
                    option.value = '';
                    option.disabled = true;
                    universitySelect.appendChild(option);
                }

                // 步骤 2: 恢复选中状态（必须在填充选项之后）
                if (data.selected_university && data.selected_university.id) {
                    setTimeout(function() {
                        universitySelect.value = data.selected_university.id;
                    }, 0);
                } else if (universitySelect.options.length > 0 && universitySelect.options[0].value) {
                    // 没有指定选中院校时，自动选择第一个
                    universitySelect.selectedIndex = 0;
                }

                // 步骤 3: 更新地区下拉框
                const previousRegion = universityRegionSelect.value;
                universityRegionSelect.innerHTML = '';
                if (data.regions && data.regions.length > 0) {
                    data.regions.forEach(regionItem => {
                        const option = document.createElement('option');
                        option.value = regionItem.value;
                        option.textContent = regionItem.label;
                        universityRegionSelect.appendChild(option);
                    });
                }
                
                // 高职分类考试强制设置为福建
                if (examType === 'VE') {
                    universityRegionSelect.value = '福建';
                } else if (previousRegion) {
                    universityRegionSelect.value = previousRegion;
                }

                // 步骤 4: 更新办学层次下拉框
                const previousLevel = universityLevelSelect.value;
                universityLevelSelect.innerHTML = '';
                if (data.levels && data.levels.length > 0) {
                    data.levels.forEach(levelItem => {
                        const option = document.createElement('option');
                        option.value = levelItem.value;
                        option.textContent = levelItem.label;
                        universityLevelSelect.appendChild(option);
                    });
                }
                
                // 根据考试类型设置层次值
                if (isEditMode && data.selected_level) {
                    universityLevelSelect.value = data.selected_level;
                } else if (examType === 'VE' && !isEditMode) {
                    universityLevelSelect.value = 'JC';
                } else if (previousLevel) {
                    universityLevelSelect.value = previousLevel;
                }

                // 步骤 5: 编辑场景下校正显示值
                if (isEditMode && data.selected_region) {
                    universityRegionSelect.value = data.selected_region;
                }
                if (isEditMode && data.selected_level) {
                    universityLevelSelect.value = data.selected_level;
                }
                
                // 步骤 6: 仅在新增场景且未指定参数时设置默认值
                if (!isEditMode && !region && !level) {
                    setDefaultValues(examType);
                }
            })
            .catch(error => {
                console.error('[联动刷新] 获取院校数据失败:', error);
                universitySelect.innerHTML = '<option value="">加载失败，请重试</option>';
            });
    }

    // 初始化函数：页面加载时触发一次联动刷新
    function initializeForm() {
        const initialExamType = examTypeSelect.value || 'GK';
        const initialRegion = universityRegionSelect.value || '福建';
        const initialLevel = universityLevelSelect.value || 'UG';
        const selectedUniversityId = universitySelect.value;

        // 判断是否为编辑场景
        if (window.location.pathname.includes('/change/')) {
            // 编辑场景：让后端从选中院校获取实际信息，不传 region 和 level
            updateUniversityOptions(initialExamType, null, null, selectedUniversityId, true);
        } else {
            // 新增场景：强制设置默认值并触发联动刷新
            setDefaultValues(initialExamType, true); // 强制设置默认值
            updateUniversityOptions(initialExamType, '福建', 'UG', null, false);
        }

        // 特殊处理：锁定 VE 下的院校所在地区，并用隐藏域提交
        applyVERegionLock();
    }

    // 页面加载完成后执行初始化
    initializeForm();
    applyProvinceExamTypeFilter();
    applyProvinceBatchFilter();
    applyExamTypeBatchFilter();

    // 事件监听器
    if (provinceSelect) {
        provinceSelect.addEventListener('change', function () {
            applyProvinceExamTypeFilter();
            applyProvinceBatchFilter();
        });
    }

    examTypeSelect.addEventListener('change', function () {
        const examType = this.value;
        // 动态处理字段锁定状态
        applyVERegionLock();
        // 统一调用默认值设置函数
        setDefaultValues(examType, true); // 强制设置默认值
        // 调用时传递正确的 region 和 level 值
        updateUniversityOptions(examType, '福建', examType === 'VE' ? 'JC' : 'UG');
        applyExamTypeBatchFilter();
    });

    universityRegionSelect.addEventListener('change', function () {
        const region = this.value;
        const level = universityLevelSelect.value;
        updateUniversityOptions(examTypeSelect.value, region, level);
    });

    universityLevelSelect.addEventListener('change', function () {
        const level = this.value;
        const region = universityRegionSelect.value;
        updateUniversityOptions(examTypeSelect.value, region, level);
    });
});