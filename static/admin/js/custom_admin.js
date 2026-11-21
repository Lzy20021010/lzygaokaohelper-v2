// 精确隐藏密码字段的技术信息
document.addEventListener('DOMContentLoaded', function() {
    // 隐藏包含算法信息的段落
    var techInfoParagraphs = document.querySelectorAll('.field-password div[disabled] p');
    techInfoParagraphs.forEach(function(element, index) {
        // 第一个p标签包含技术信息（算法、迭代次数等）
        if (index === 0 && 
            (element.textContent.includes('算法') || 
             element.textContent.includes('pbkdf2_sha256') ||
             element.textContent.includes('迭代次数') ||
             element.textContent.includes('盐:') ||
             element.textContent.includes('哈希:'))) {
            element.style.display = 'none';
        }
        // 保留第二个p标签（重置密码按钮）
    });
    
    // 确保帮助信息仍然显示
    var helpElements = document.querySelectorAll('.field-password .help');
    helpElements.forEach(function(element) {
        element.style.display = 'block';
    });
});
