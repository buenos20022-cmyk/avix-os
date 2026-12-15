import re, sys
p = "lib/DockRenderer.vala"
t = open(p, encoding="utf-8").read()
old = re.search(r"static double easing_bounce \(double t, double d, double n\)\n(.*?)\n\t\t}\n", t, re.S)
assert old, "easing_bounce not found"
new = """static double easing_bounce (double t, double d, double n)
			requires (t >= 0.0 && d > 0.0 && n >= 1.0)
			requires (t <= d)
		{
			// AVIX: отскок как у мяча. Каждый подъём — парабола (свободный полёт), каждый следующий
			// ниже предыдущего в 1/restitution раз и короче в sqrt раз (время полёта ~ sqrt высоты).
			// Запуск программы (n = 2): три затухающих отскока; просьба внимания (n = 1): один.
			int bounces = (n >= 2.0 ? 3 : 1);
			double restitution = 0.4;
			double q = Math.sqrt (restitution);
			double total = 0.0, s = 1.0;
			for (int i = 0; i < bounces; i++) {
				total += s;
				s *= q;
			}
			double p = t / d * total;
			double h = 1.0;
			s = 1.0;
			for (int i = 0; i < bounces; i++) {
				if (p <= s) {
					double u = p / s;
					return h * 4.0 * u * (1.0 - u);
				}
				p -= s;
				s *= q;
				h *= restitution;
			}
			return 0.0;
		}
"""
t = t[:old.start()] + new + t[old.end():]
open(p, "w", encoding="utf-8").write(t)
print("patched")