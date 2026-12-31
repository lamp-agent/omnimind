# Chinese PDF fixture font

TableFixtureSC is a static subset of [Noto Sans SC](https://github.com/google/fonts/tree/main/ofl/notosanssc). The generator keeps printable ASCII and the Chinese characters in these table examples, selects weight 400 and changes the font family name. The font is distributed under the [SIL Open Font License 1.1](OFL.txt). The application does not load this fixture.

To regenerate it, download [NotoSansSC\[wght\].ttf](https://raw.githubusercontent.com/google/fonts/main/ofl/notosanssc/NotoSansSC%5Bwght%5D.ttf) to a separate directory. Verify the original SHA-256 `a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da`. Use Python 3.12 and `fonttools==4.69.1`.

~~~sh
python benchmarks/fixtures/cjk/subset_font.py '/path/to/NotoSansSC[wght].ttf'
~~~

The expected SHA-256 of `TableFixtureSC.ttf` is `11dc3673668ae8fbb05c3b2e98802d1197bef6ce3a271fdcf891b7942e15c61b`. Keep the license with any redistributed copy.
