// Three-valued zero-delay interpreter for the scalar cell DAG emitted by
// projection_activity.py. A step samples inputs, checks the pre-edge outputs,
// captures D simultaneously, then settles the new register state.
#include <array>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
using namespace std;

struct Gate {
    int y, table, n;
    array<int,6> input;
};
struct Flop { int d, q, qn, next; };
struct Count { int rise=0, fall=0, unknown=0; };

int main() {
    ifstream f("circuit");
    f.exceptions(ios::failbit | ios::badbit);
    int width, nphase, nt, ng, nf, ni, no;
    f >> width >> nphase >> nt >> ng >> nf >> ni >> no;
    vector<string> tables(nt);
    for (auto &t : tables) f >> t;
    vector<Gate> gates(ng);
    for (auto &g : gates) {
        f >> g.y >> g.table >> g.n;
        for (int j=0; j<g.n; ++j) f >> g.input.at(j);
    }
    vector<Flop> flops(nf);
    for (auto &r : flops) f >> r.d >> r.q >> r.qn;
    vector<int> in(ni), out(no);
    for (auto &b : in) f >> b;
    for (auto &b : out) f >> b;
    vector<unsigned char> val(width,2), prior(width,2);
    vector<vector<Count>> counts(nphase,vector<Count>(width));
    auto settle = [&](int phase) {
        for (const auto &g : gates) {
            int idx=0;
            for (int j=0; j<g.n; ++j) idx=idx*3+val[g.input[j]];
            val[g.y]=tables[g.table][idx]-'0';
        }
        if (phase>=0) {
            auto &bin=counts.at(phase);
            for (int i=0; i<width; ++i) {
                if (prior[i]==2 || val[i]==2) ++bin[i].unknown;
                else if (prior[i]!=val[i]) {
                    if (val[i]) ++bin[i].rise;
                    else ++bin[i].fall;
                }
            }
        }
        prior=val;
    };
    int phase, cycles=0;
    string stimulus, expected;
    while (cin >> phase >> stimulus >> expected) {
        if (int(stimulus.size())!=ni || int(expected.size())!=no)
            throw runtime_error("bad stimulus width");
        for (int i=0; i<ni; ++i) val[in[i]]=stimulus[i]-'0';
        settle(phase);
        for (int i=0; i<no; ++i)
            if (expected[i]!='-' && val[out[i]]!=expected[i]-'0') {
                cerr << "output mismatch at cycle " << cycles << " bit " << i
                     << " got " << int(val[out[i]]) << " expected " << expected[i] << endl;
                return 1;
            }
        for (auto &r : flops) r.next=val[r.d];
        for (const auto &r : flops) {
            val[r.q]=r.next;
            val[r.qn]=r.next==2 ? 2 : 1-r.next;
        }
        settle(phase);
        ++cycles;
    }
    cout << cycles << '\n';
    for (int p=0; p<nphase; ++p)
        for (int i=0; i<width; ++i) {
            auto c=counts[p][i];
            if (c.rise || c.fall || c.unknown)
                cout << p << ' ' << i << ' ' << c.rise << ' ' << c.fall << ' ' << c.unknown << '\n';
        }
}
