# Fork 版本记录

## 5.2.0+lat.1

- 内置《社会学研究》引文样式。在 Markdown 的 YAML 中设置 `csl: shxyj.csl` 即可使用。文末参考文献先列中文，再列外文。
- 引文引擎支持 CSL-M 的 `default-locale-sort="zh-CN"`。在声明该属性的样式中，中文排序键使用无声调拼音，常见多音姓自动采用姓氏读音。Word 保留原有汉字署名。
- 新增运行依赖 `pypinyin>=0.55.0`，并增加排序回归和 Word 导出测试。此版本以 upstream 5.2.0 为基线。
