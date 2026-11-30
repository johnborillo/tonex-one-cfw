# NAM reference attribution

`nam_lstm.h` implements the single-layer, mono LSTM layout/equations described by
the upstream [NeuralAmpModelerCore NAM/lstm.cpp](https://github.com/sdatkinson/NeuralAmpModelerCore/blob/main/NAM/lstm.cpp).
The host verification uses the upstream implementation as its numerical reference.
Generated test weights come from that repository's example model; they are not
IK firmware or a claim of support for all NAM architectures.

Reference revision: `d3189ed482ded880c128bf312941266c4fa5ceec`.
The upstream license is reproduced below. The fixture preparation tool also
copies this license beside generated weights.

MIT License

Copyright (c) 2023 Steven Atkinson

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## A2 WaveNet kernel

`nam_a2.h` implements the fixed NAM "A2" WaveNet shape following
NeuralAmpModelerCore `NAM/wavenet/a2_fast.cpp` and the generic WaveNet
(revision `d3189ed482ded880c128bf312941266c4fa5ceec`, MIT, notice above).
Model weights are not vendored: `tools/prepare_a2_model.py` exports them from a
user-supplied `.nam` into the ignored `fw/dsp/_build/` directory.
