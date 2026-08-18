import FilmGrain from "./FilmGrain";
import FrostedGlassReveal from "./FrostedGlassReveal";
import ParticleScene from "./ParticleScene";

export default function AnimatedParticleBackground() {
  return (
    <div className="ambient-background" aria-hidden="true">
      <ParticleScene />
      <div className="particle-atmosphere" />
      <FrostedGlassReveal />
      <FilmGrain />
    </div>
  );
}
